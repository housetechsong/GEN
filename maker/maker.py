"""The whole way from a photo to a finished module.

    read the visible text -> first draft -> up to 14 improvement steps -> safety checks -> lean

After every step a judge compares the new version with the one before it, and only a version that is not worse is kept.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

from openai import APIConnectionError
from witness_client import ExchangePending, RenderRejected, RenderUnavailable, WitnessError

from . import budget, edits, leaning, module, outline, pictures, prompts
from . import settings as s
from .calls import DROPPED, Call, CallFailed, Content, Desk, Models
from .checks import speed
from .checks.stretch import stretches_by_edits, stretches_whole_object
from .checks.syntax import fix_module
from .fallback import plain_shape
from .renderer import Renderer, Service
from .schedule import LEFTOVER, LONG, SAVINGS, SHORT, TAIL, Step

# After these the photo must be tried again later. Any other error ends with the best version so far.
TRY_LATER = (APIConnectionError, CallFailed, WitnessError, ExchangePending, RenderUnavailable, *DROPPED)
SERVICE_DOWN = (ExchangePending, WitnessError, RenderUnavailable)


@dataclass(eq=False)
class Version:
    """One version of the module that passed the validator."""

    code: str  # as the model wrote it
    source: str  # with library and wrapper
    views: list[bytes]  # close-ups from the four front cameras
    painted: list[bytes]  # the same on the photo's background colour, may be empty
    around: bytes  # the grid of views around the object
    judged: list[bytes]  # the two views that the comparing judge sees
    parent: Version | None = None

    def line(self) -> Iterator[Version]:
        """This version and those it was made from."""
        version: Version | None = self
        while version is not None:
            yield version
            version = version.parent


def make(photo: bytes, models: Models, renders: Service) -> str:
    renderer = Renderer(renders)
    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="maker") as pool:
        desk = Desk(models, pool, leaning.kept_credits())
        maker = Maker(photo, desk, renderer)
        try:
            source = maker.make()
        except TRY_LATER:
            raise
        except Exception:
            best = maker.best
            return best if best and not is_stretched(best) else plain_shape(photo)
        try:
            return leaning.choose(photo, source, renderer, desk)
        except TRY_LATER:
            raise
        except Exception:
            return source


def is_stretched(code: str) -> bool:
    """Whether the whole object is scaled unevenly, which the competition does not allow."""
    return stretches_whole_object(code) or stretches_by_edits(code)


def needs_repair(code: str) -> bool:
    """Whether the last checks would repair this module or go back to an older one."""
    try:
        work = speed.texture_work(code)
        slow = work is not None and work.ms >= speed.LIMIT_MS
        return slow or speed.builds_too_long(code) or is_stretched(code)
    except Exception:
        return True


def words(text: str) -> dict[str, Any]:
    return {"type": "input_text", "text": text}


def older(newest: Version, others: Sequence[Version]) -> Iterator[Version]:
    """The versions that `newest` was made from, then the others with those they were made from, each once."""
    seen = {id(newest)}
    for start in (newest.parent, *others):
        for version in start.line() if start else ():
            if id(version) in seen:
                break
            seen.add(id(version))
            yield version


class Maker:
    def __init__(self, photo: bytes, desk: Desk, renderer: Renderer) -> None:
        self.photo, self.desk, self.renderer = photo, desk, renderer
        self.budget = desk.budget
        self.best: str | None = None  # what to deliver when something breaks
        self.target = pictures.part(photo, "png")
        self.slanted = outline.slanted_long_object(photo)
        self.face_on = self.waits_to_stand = False
        self.visible_text = ""
        self.backdrop = pictures.background(photo)
        self.square = pictures.object_square(photo)
        self.closeup: Content = []
        self.notes = ""  # what the judge said about the last two versions
        self.finishing = False  # the short schedule's edits by FINISHER have begun
        self.finisher_cap = s.OUTPUT_FINISHER
        self.leftover_edits = 0  # cheap edits tried after those by FINISHER
        self.schedule, self.long = SHORT, False
        self.ended = False  # the credits do not allow the planned steps any more
        self.edit_shares: list[float] = []  # length of the edits so far, compared with the module
        self._plain_photo: bool | None = None

    # ---- the way from start to end ----

    def make(self) -> str:
        closeup = pictures.closeup(self.photo)
        self.closeup = [pictures.part(closeup)] if closeup is not None else []
        self.visible_text = self.read_text() + (self.checklist() if s.CHECKLIST else "")
        draft = self.first_draft()
        if draft is None:
            return plain_shape(self.photo)
        self.best = draft.source
        if s.TWO_DRAFTS:
            draft = self.closer_draft(draft)
            self.best = draft.source
        self.face_on = self.waits_to_stand = self.should_face_on(draft)
        last = self.extra_edits(self.improve(draft))
        winner = self.without_stretch(last)
        allowed = next((v for v in (winner, *older(winner, (last, draft))) if not is_stretched(v.code)), None)
        if allowed is None:
            return plain_shape(self.photo)
        winner = allowed
        self.best = winner.source
        with self.renderer.keeping(s.ROOM_LAST):
            others = (last, draft)
            winner = self.fast_enough(winner, others)
            self.best = winner.source
            return self.finished(winner, others)

    def first_draft(self) -> Version | None:
        shorter = [words(prompts.text("draft_guard"))]
        tries: tuple[tuple[int, str, Content], ...] = (
            (s.ID_DRAFT, "high", []),
            (s.ID_DRAFT_AGAIN, "high", shorter),
            (s.ID_DRAFT_AGAIN + 5, "xhigh", shorter),
        )
        if s.STRONG_DRAFT:
            strong = self.request(s.ID_DRAFT_STRONG, s.FINISHER, "high", [])
            strong.cap = s.OUTPUT_USUAL
            if version := self.build(strong):
                return version
        return next(
            (v for v in (self.build(self.request(id, s.SOL, effort, extra)) for id, effort, extra in tries) if v), None
        )

    def closer_draft(self, first: Version) -> Version:
        """The first draft or a second answer to the same request, whichever the judge finds closer to the photo."""
        other = self.build(self.request(s.ID_DRAFT_OTHER, s.SOL, "high", []))
        if other is None or is_stretched(other.code):
            return first
        closer = other if self.not_worse(first, other, s.ID_JUDGE, 2, draw=0.0) else first
        self.notes = ""  # they are about two separate drafts, not about a change
        return closer

    def improve(self, version: Version) -> Version:
        for index in range(len(SHORT)):
            if self.renderer.short_of(s.ROOM_STEPS):
                break
            version = self.advance(
                version, self.step(index, version) if index or not s.FINISHER_FIRST_STEP else SHORT[0], index
            )
            self.best = version.source
        return version

    def advance(self, version: Version, step: Step, index: int) -> Version:
        """One step: asks for a better version and keeps it unless the judge finds it worse."""
        after = self.judge_costs(step.angles)
        call = self.fitting_rewrite(version, step, index, after)
        sent = self.budget.calls
        child = self.build(call, version.code if step.edit else None, after) if call else None
        if call is None or self.budget.calls == sent or (call.model, call.effort) != self.schedule[index].worker:
            self.ended = True
        if (
            call
            and child is None
            and call.id in self.desk.cut_off
            and call.effort == "max"
            and step.fallback
            and not step.edit
        ):
            again = self.rewrite(call.id + s.ID_RESEND, step.fallback, version, step)
            if self.desk.fits(again, after):
                self.ended = True
                child = self.build(again, None, after)
        if child is None:
            return version
        if step is LEFTOVER and needs_repair(child.code):  # the credits for a repair are gone
            return version
        child.parent = version
        number = s.ID_JUDGE + 10 * (index + 1)
        return child if self.not_worse(version, child, number, step.angles, draw=step.draw) else version

    def fitting_rewrite(self, version: Version, step: Step, index: int, after: Sequence[float]) -> Call | None:
        """The request for a step, with a cheaper model or a lower output cap when the credits get short."""
        if step.worker is None:
            return None
        number = s.ID_STEP * (index + 1)
        call = self.rewrite(number, step.worker, version, step)
        if step.fallback and not self.desk.fits(call, after):
            call = self.rewrite(number, step.fallback, version, step)
        least = s.SMALLEST_EDIT if step.edit else s.SMALLEST_REWRITE
        while not self.desk.fits(call, after):
            if call.cap <= least:
                return None
            call.cap = max(least, call.cap - 1000)
        return call

    def extra_edits(self, version: Version) -> Version:
        """Two more small edits when the long schedule ended with credits left."""
        if self.ended or self.finishing:
            return version
        for index, step in enumerate(TAIL, len(self.schedule)):
            if self.renderer.short_of(s.ROOM_STEPS) or is_stretched(version.code):
                break
            assert step.worker and step.fallback
            call = self.rewrite(s.ID_STEP * (index + 1), step.worker, version, step)
            call.cap = s.OUTPUT_TAIL
            if not self.desk.fits(call):
                call = self.rewrite(call.id, step.fallback, version, step)
                call.cap = s.OUTPUT_TAIL
            after = [
                self.question(0, b"", b"", angle, s.OUTPUT_ASK_TAIL).usual_cost
                for angle in s.JUDGE_ANGLES[: step.angles]
            ]
            kept = self.desk.kept_for_lean
            if not self.budget.allows([call.usual_cost, *after], keep_calls=2) or not self.budget.allows(
                [kept, call.full_cost, *after]
            ):
                break
            child = self.build(call, version.code, keep=after)
            if child is not None:
                child.parent = version
                number = s.ID_JUDGE + 10 * (index + 1)
                if not is_stretched(child.code) and self.not_worse(
                    version, child, number, step.angles, s.OUTPUT_ASK_TAIL
                ):
                    version = child
            self.best = version.source
        return version

    # ---- the choice of the next step ----

    def step(self, index: int, version: Version) -> Step:
        if index >= s.FINISHER_FIRST_STEP and not self.long:
            cap, need = self.finisher_room(version)
            if cap >= need or self.finishing:
                begun, self.finishing, self.finisher_cap = self.finishing, True, cap
                if cap >= need:
                    return SHORT[index]
                if begun and cap >= s.FINISHER_LIGHT_NEED:
                    return replace(SHORT[index], worker=(s.FINISHER, "medium"))
                if self.leftover_edits < s.LEFTOVER_EDITS and not needs_repair(version.code):
                    self.leftover_edits += 1
                    return LEFTOVER
                return replace(SHORT[index], worker=None)
            self.schedule, self.long = LONG, True
        return self.affordable(index, version)

    def finisher_room(self, version: Version) -> tuple[int, int]:
        """The output cap that the credits allow for an edit by FINISHER with its two questions, and the cap it needs."""
        chars = len(self.instructions()) + len(version.code) + s.EDIT_TEXT_CHARS + 3000
        judge = budget.estimate(s.SOL, 900, 3, s.OUTPUT_ASK_FINISHER)
        reading = (chars / budget.CHARS_PER_TOKEN + 8 * budget.TOKENS_PER_IMAGE) * budget.price(s.FINISHER, "input")
        left = budget.USABLE - self.budget.credits - self.desk.kept_for_lean - 2 * judge - reading
        need = min(s.FINISHER_NEED, int(len(version.code) / budget.CHARS_PER_TOKEN) + s.FINISHER_THINKING)
        return min(s.OUTPUT_FINISHER, int(left // budget.price(s.FINISHER, "output"))), need

    def affordable(self, index: int, version: Version) -> Step:
        """The next step of the long schedule, made cheaper when the steps after it would not fit the credits."""
        steps = list(LONG[index:])
        chars = len(version.code) * (1 + (s.MODULE_GROWTH - 1) * len(steps) / 9)
        size = chars / budget.CHARS_PER_TOKEN
        shares = self.edit_shares
        share = min(1.0, max(s.EDIT_SHARE_LEAST, sum(shares) / len(shares))) if shares else s.EDIT_SHARE_GUESS
        text = int(len(self.instructions()) + chars + s.EDIT_TEXT_CHARS + 400)
        judge_costs = {angles: sum(self.judge_costs(angles)) for angles in (1, 2)}
        most = budget.USABLE - self.desk.kept_for_lean

        def fits() -> bool:
            spent = self.budget.credits
            for step in steps:
                if step.worker is None:
                    continue
                model, effort = step.worker
                cap = self.usual_cap(model, effort)
                if model == s.SOL and effort != "max":
                    cap = self.desk.capped("edit" if step.edit else "whole", cap)
                judge = judge_costs[step.angles]
                held = budget.estimate(model, text, 7, held_output(model, effort, step.edit, size, cap))
                if spent + held + judge > budget.USABLE or spent + budget.estimate(model, text, 7, cap) > most:
                    return False
                guess = s.OUTPUT_BY_EFFORT.get(effort, s.OUTPUT_USUAL) // 4  # also for CAREFUL, whose cap is lower
                thinking = self.desk.thinking.get((model, effort), guess)
                reading = (text - chars) / budget.CHARS_PER_TOKEN + 7 * budget.TOKENS_PER_IMAGE + size
                writing = thinking + size * (share if step.edit else 1.0)
                spent += budget.price(model, "input") * reading + budget.price(model, "output") * writing
                if spent + judge > budget.USABLE:
                    return False
                spent += step.angles * self.desk.judge_cost if self.desk.judge_cost else judge
            return True

        for change, number in SAVINGS:
            at = number - index
            if not 0 <= at < len(steps) or (change == "drop" and at == 0):
                continue
            if change == "high" and LONG[number].worker == (s.SOL, "max"):
                continue
            if fits():
                break
            worker = steps[at].worker
            if worker is None:
                continue
            if change == "drop":
                steps[at] = replace(steps[at], worker=None)
            elif change == "xhigh" and worker == (s.SOL, "max"):
                steps[at] = replace(steps[at], worker=(s.SOL, "xhigh"), fallback=(s.SOL, "high"))
            elif change == "high" and worker == (s.SOL, "xhigh"):
                steps[at] = replace(steps[at], worker=(s.SOL, "high"), fallback=None)
        return steps[0]

    # ---- requests ----

    def instructions(self, reply: str = "module") -> str:
        return prompts.builder(reply, slanted=self.slanted, face_on=self.face_on, visible_text=self.visible_text)

    def usual_cap(self, model: str, effort: str) -> int:
        caps = {s.FINISHER: self.finisher_cap, s.CAREFUL: s.OUTPUT_CAREFUL}
        return caps[model] if model in caps else s.OUTPUT_BY_EFFORT.get(effort, s.OUTPUT_USUAL)

    def request(self, number: int, model: str, effort: str, extra: Content, reply: str = "module") -> Call:
        """A request for code. `reply` is module, edits or lines."""
        content = [words(prompts.text("target")), self.target, *self.closeup, *extra]
        return Call(number, model, effort, self.instructions(reply), content, self.usual_cap(model, effort))

    def rewrite(self, number: int, worker: tuple[str, str], version: Version, step: Step, order: str = "") -> Call:
        """A request to improve a version. `order` is what has to be done, when that is not the step's usual work."""
        model, effort = worker
        try:
            shown, paired = [pictures.beside(self.square, view) for view in version.painted or version.views], True
        except Exception:
            shown, paired = version.painted or version.views, False
        title = CLOSEUPS + (PAINTED if version.painted else "") + (PAIRED if paired else "")
        by_line = step.edit and model == s.FINISHER
        reply = "lines" if by_line else "edits" if step.edit else "full"
        focus = self.focus(step.focus) + (order or self.notes + step.nudge(self.slanted))
        text = prompts.rewrite(reply, focus, edits.numbered(version.code) if by_line else version.code)
        extra = [words(title), *map(pictures.part, shown), pictures.part(version.around)]
        if step.focus.startswith("surface"):
            extra += self.details(version)
        extra.append(words(text))
        call = self.request(number, model, effort, extra, reply if step.edit else "module")
        call.kind = "edit" if step.edit else "whole"
        if model == s.SOL and effort != "max":
            call.cap = self.desk.capped(call.kind, call.cap)
        call.held = held_output(model, effort, step.edit, len(version.code) / budget.CHARS_PER_TOKEN, call.cap)
        return call

    def details(self, version: Version) -> Content:
        """Enlarged surfaces of the photo beside those of the version, seen from the side that is closer to the photo."""
        try:
            view = version.judged[0]
            target = outline.Photo(self.photo).sure_mask()
            if target is not None:
                masks = [outline.render_mask(outline.small(judged)) for judged in version.judged]
                fit = [outline.overlap(target, mask) if mask.any() else 0.0 for mask in masks]
                view = version.judged[fit.index(max(fit))]
            pairs = pictures.detail_pairs(self.square, view)
        except Exception:
            return []
        return [words(prompts.text("details")), *map(pictures.part, pairs)] if pairs else []

    def focus(self, name: str) -> str:
        if name == "materials":
            if self._plain_photo is None:
                try:
                    self._plain_photo = outline.Photo(self.photo).sure_mask() is None
                except Exception:
                    self._plain_photo = False
            name = "materials_plain_photo" if self._plain_photo else name
        return prompts.text(f"focus_{name}") if name else ""

    # ---- versions ----

    def build(
        self, call: Call, base: str | None = None, after: Sequence[float] = (), keep: Sequence[float] | None = None
    ) -> Version | None:
        """Sends the request, renders the module of its reply and has it repaired once when the validator rejects it.
        `after` are costs that follow a repair, `keep` are costs that must still fit when a repair is sent."""
        reply = self.desk.send_one(call)
        if reply is None:
            return None
        if base is None:
            code = module.find_module(reply.output_text)
        else:
            apply = edits.by_lines if call.model == s.FINISHER else edits.by_search
            code = self.edited(apply(base, reply.output_text), reply, base)
        if code is None:
            return None
        code = fix_module(code)
        made = self.render(code)
        return made if isinstance(made, Version) else self.repaired(call, code, made, after, keep)

    def edited(self, result: edits.Edited, reply: Any = None, base: str = "") -> str | None:
        if result.code is None or not module.EXPORT.search(result.code):
            return None
        if reply is not None:
            length = max(1.0, len(base) / budget.CHARS_PER_TOKEN)
            self.edit_shares.append(1.0 if result.whole else visible_output(reply) / length)
        return result.code

    def repaired(
        self, call: Call, code: str, errors: str, after: Sequence[float], keep: Sequence[float] | None
    ) -> Version | None:
        if self.renderer.short_of(s.ROOM_STEPS):
            return None
        number, vertices = call.id + s.ID_REPAIR, module.too_many_vertices(errors)
        if vertices:
            text = prompts.repair_vertices(vertices, s.VERTEX_LIMIT, s.VERTEX_GOAL, code)
            repair = self.request(number, s.SOL, "high", [words(text)], "edits")
        else:
            text = prompts.text("repair").format(errors=module.own_line_numbers(errors), source=code)
            repair = self.request(number, s.SOL, call.effort, [words(text)])
        size = len(code) / budget.CHARS_PER_TOKEN
        repair.held = held_output(s.SOL, repair.effort, bool(vertices), size, repair.cap)
        if not self.desk.fits(repair, after):
            return None
        if keep is not None and not self.budget.allows([repair.usual_cost, *keep], keep_calls=2):
            return None
        reply = self.desk.send_one(repair)
        if reply is None:
            return None
        if vertices:
            fixed = self.edited(edits.by_search(code, reply.output_text))
        else:
            fixed = module.find_module(reply.output_text)
        made = self.render(fix_module(fixed)) if fixed is not None else None
        return made if isinstance(made, Version) else None

    def render(self, code: str) -> Version | str:
        """The version with its pictures, or the validator's errors."""
        source = module.complete(code)
        try:
            front = self.renderer.render(source, s.FRONT)
            views = pictures.close_views(front)
            around = pictures.jpeg(pictures.load(self.renderer.render(source, s.AROUND)))
        except RenderRejected as refused:
            return refused.detail_json
        painted: list[bytes] = []
        if self.backdrop and not self.renderer.short_of(s.ROOM_PAINTED):
            try:
                on_backdrop = self.renderer.render(source, replace(s.FRONT, bg_color=self.backdrop))
                painted = pictures.close_views(front, on_backdrop)
            except Exception:
                painted = []
        judged = [pictures.png(view) for view in pictures.quarters(pictures.load(front))[:2]]
        return Version(code, source, views, painted, around, judged)

    # ---- the comparing judge ----

    def question(self, number: int, first: bytes, second: bytes, angle: str, cap: int) -> Call:
        content = [
            words("Reference image (target object):"),
            self.target,
            words("3D model 1:"),
            pictures.part(first),
            words("3D model 2:"),
            pictures.part(second),
            words(prompts.text("judge").format(angle_desc=angle)),
        ]
        return Call(number, s.SOL, "high", prompts.text("judge_system"), content, cap, prompts.PENALTIES, judges=True)

    def judge_costs(self, angles: int) -> tuple[float, ...]:
        cap = s.OUTPUT_ASK_FINISHER if self.finishing else s.OUTPUT_ASK
        return tuple(self.question(0, b"", b"", angle, cap).usual_cost for angle in s.JUDGE_ANGLES[:angles])

    def not_worse(
        self,
        old: Version,
        new: Version,
        number: int,
        angles: int,
        cap: int = s.OUTPUT_ASK,
        draw: float = s.JUDGE_DRAW,
    ) -> bool:
        """Asks which version is closer to the photo, once for each angle and with the order of the two changed."""
        if self.waits_to_stand and self.stands(new):
            self.waits_to_stand = False
            self.notes = ""
            return True
        cap = min(cap, s.OUTPUT_ASK_FINISHER if self.finishing else s.OUTPUT_ASK)
        calls = []
        for at, angle in enumerate(s.JUDGE_ANGLES[:angles]):
            pair = (old.judged[at], new.judged[at]) if at == 0 else (new.judged[at], old.judged[at])
            calls.append(self.question(number + at, *pair, angle, cap))
        if not self.budget.allows([call.planned_cost for call in calls]) or not self.desk.fits_in_full(calls):
            self.notes = ""
            self.ended = True
            return False
        gains, remarks = [], []
        for at, reply in enumerate(self.desk.send(calls)):
            try:
                marks: Any = json.loads(reply.output_text) if reply is not None else None
                one, two = float(marks["penalty_1"]), float(marks["penalty_2"])
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
            gains.append(one - two if at == 0 else two - one)
            remarks.append((at, str(marks.get("issues", "")).strip()[:900]))
        kept = bool(gains) and sum(gains) / len(gains) >= -draw
        self.notes = judge_notes(remarks, kept)
        return kept

    # ---- questions about the photo ----

    def read_text(self) -> str:
        """The words on the object, read twice, as an addition to the instructions."""
        content = [words(prompts.text("read_text")), self.target, *self.closeup]
        system, cap = prompts.text("read_text_system"), s.OUTPUT_READ_TEXT
        first = Call(s.ID_TEXT_READ, s.SOL, "high", system, content, cap, prompts.VISIBLE_TEXT)
        try:
            reply = self.desk.send_one(first)
            found = json.loads(reply.output_text)["texts"] if reply is not None else []
        except (ValueError, TypeError, KeyError, AttributeError):
            return ""
        found, agreed = found[:12], None
        if any(readable(item.get("text", "")) for item in found):
            second = Call(s.ID_TEXT_CHECK, s.SOL, "max", system, content, cap, prompts.VISIBLE_TEXT)
            try:
                reply = self.desk.send_one(second)
                if reply is not None:
                    agreed = {letters(item.get("text", "")) for item in json.loads(reply.output_text)["texts"]}
            except (ValueError, TypeError, KeyError, AttributeError):
                agreed = None
        lines = []
        for item in found:
            text = str(item.get("text", "")).strip()
            if readable(text) and (agreed is None or letters(text) in agreed):
                where, colour, style, size = (item.get(name, "") for name in ("where", "colour", "style", "size"))
                lines.append(f'- "{text}" on {where}; colour: {colour}; style: {style}; size: {size}')
        return VISIBLE_TEXT + "\n".join(lines) if lines else ""

    def checklist(self) -> str:
        """Every part and mark that the photo shows, as an addition to the instructions."""
        content = [words(prompts.text("checklist")), self.target, *self.closeup]
        system, cap = prompts.text("checklist_system"), s.OUTPUT_CHECKLIST
        reply = self.desk.send_one(Call(s.ID_CHECKLIST, s.SOL, "high", system, content, cap, prompts.CHECKLIST))
        lines = []
        try:
            for item in json.loads(reply.output_text)["items"][:24] if reply is not None else []:
                what, count, where, look = (
                    str(item[name]).strip()[:240] for name in ("what", "count", "where", "look")
                )
                lines.append(f"- {what} (count: {count}); {where}; {look}")
        except (ValueError, TypeError, KeyError, AttributeError):
            return ""
        return CHECKLIST + "\n".join(lines) if lines else ""

    def should_face_on(self, draft: Version) -> bool:
        """Whether the draft lies flat although the photo shows the broad face of a thin flat object."""
        if self.slanted or module.TILT not in draft.source:
            return False
        try:
            size = self.level_size(draft)
        except Exception:
            return False
        try:
            if size is None or size[0] >= s.FLAT_HEIGHT * size[1]:
                return False
            photo = outline.Photo(self.photo)
            masks = (photo.mask(strictness) for strictness in (1.0, 0.75, 0.5))
            mask = next((mask for mask in masks if mask is not None), None)
            if mask is None:
                return False
            tall, wide = outline.box(mask)
            if 1.0 / float(wide / tall) < s.FLAT_PHOTO_HEIGHT:
                return False
            content = [words(prompts.text("face_on")), self.target]
            system = prompts.text("face_on_system")
            reply = self.desk.send_one(
                Call(s.ID_FACE_ON, s.SOL, "high", system, content, s.OUTPUT_ASK, prompts.FACE_ON)
            )
            return reply is not None and json.loads(reply.output_text).get("answer") == "yes"
        except SERVICE_DOWN:
            raise
        except Exception:
            return False

    def stands(self, version: Version) -> bool:
        try:
            size = self.level_size(version)
            return size is not None and size[0] >= s.STANDING_HEIGHT * size[1]
        except SERVICE_DOWN:
            raise
        except Exception:
            return False

    def level_size(self, version: Version) -> tuple[int, int] | None:
        """Height and largest width of the object without its lean, in pixels. None when a render shows nothing."""
        level = version.source.replace(module.TILT, "", 1)
        sizes = []
        with self.renderer.not_counted():
            for camera in (s.STRAIGHT, s.STRAIGHT_SIDE):
                mask = outline.render_mask(outline.small(self.renderer.render(level, camera)))
                if mask.sum() <= 20:
                    return None
                sizes.append(outline.box(mask))
        return max(tall for tall, _ in sizes), max(wide for _, wide in sizes)

    # ---- the last checks ----

    def without_stretch(self, winner: Version) -> Version:
        """A version that does not scale the whole object unevenly: repaired by a model, or else an older one."""
        if not stretches_whole_object(winner.code):
            return winner
        for number, name in zip(s.ID_UNSTRETCH, ("unstretch_first", "unstretch_second"), strict=True):
            call = self.rewrite(number, (s.SOL, "xhigh"), winner, Step(None), " " + prompts.text(name))
            call.held, call.hard = call.cap, True
            if not self.budget.allows([self.desk.kept_for_lean, call.planned_cost], keep_calls=2):
                break
            fixed = self.build(call)
            if (
                fixed
                and not is_stretched(fixed.code)
                and module.uneven_scales(fixed.code) <= module.uneven_scales(winner.code)
            ):
                fixed.parent = winner.parent
                return fixed
        return next(
            (version for version in winner.line() if version is not winner and not is_stretched(version.code)), winner
        )

    def fast_enough(self, winner: Version, others: Sequence[Version]) -> Version:
        """The winner, or a faster version when its loops would take too long in the validator."""
        work = speed.texture_work(winner.code)
        if work is not None and work.ms >= speed.LIMIT_MS:
            faster = self.sped_up(winner, work)
            if faster is not None:
                return faster
        elif not speed.builds_too_long(winner.code):
            return winner
        versions = (version for version in older(winner, others) if not is_stretched(version.code))
        for _, version in zip(range(s.LIGHTER_CHECKS), versions, strict=False):
            if speed.is_fast(version.code):
                return version
        return winner

    def sped_up(self, winner: Version, work: speed.Work) -> Version | None:
        text = prompts.repair_speed(work.heaviest(s.SLOW_LOOPS_SHOWN), winner.code)
        call = self.request(s.ID_SPEED, s.SOL, "high", [words(text)], "edits")
        call.cap = call.held = s.OUTPUT_TAIL
        call.hard = True
        if not self.budget.allows([self.desk.kept_for_lean, call.planned_cost]):
            return None
        reply = self.desk.send_one(call)
        code = self.edited(edits.by_search(winner.code, reply.output_text)) if reply is not None else None
        if code is None:
            return None
        code = fix_module(code)
        if (
            is_stretched(code)
            or module.uneven_scales(code) > module.uneven_scales(winner.code)
            or not speed.is_fast(code)
        ):
            return None
        source = module.complete(code)
        try:
            self.renderer.render(source, s.FRONT)
        except RenderRejected:
            return None
        return Version(code, source, [], [], b"", [], parent=winner)

    def finished(self, winner: Version, others: Sequence[Version]) -> str:
        """The winner with the final wrapper and lean. When it is too slow, the newest older version that is not."""
        source, too_slow = self.finish(winner)
        if not too_slow:
            return source or winner.source
        tried, rendered = {winner.code}, 0
        for version in older(winner, others):
            if rendered == s.WALK_BACK_RENDERS:
                break
            if version.code in tried or is_stretched(version.code) or not speed.is_fast(version.code):
                continue
            tried.add(version.code)
            rendered += 1
            source, too_slow = self.finish(version)
            if source is None and not too_slow:
                return version.source
            if source is not None and not too_slow:
                return source
        return winner.source

    def finish(self, version: Version) -> tuple[str | None, bool]:
        """The version with the final wrapper, None when that is rejected, and whether the validator ran out of time."""
        before = self.renderer.timeouts
        source: str | None = module.complete(version.code, module.WRAPPER_FINAL)
        assert source is not None
        try:
            self.renderer.render(source, s.FRONT)
            source = self.leaned(source)
        except RenderRejected:
            source = None
        return source, self.renderer.timeouts > before

    def leaned(self, source: str) -> str:
        try:
            leaned = leaning.best_by_outline(self.photo, source, self.renderer)
            if leaned != source:
                self.renderer.render(leaned, s.FRONT)
            return leaned
        except SERVICE_DOWN:
            raise
        except Exception:
            return source


CLOSEUPS = "Current module, in order: 30 degrees left, 30 degrees right, from slightly below, from above; then the second-stage grid."
PAINTED = (
    " These four close-ups are drawn on the photo's own background colour so that tones and pale parts compare "
    "directly with the photo; the judge's first stage shows the same views on white."
)
PAIRED = (
    " In each of the four close-ups the target photo, cropped to the object, is on the left and the module from that camera is on "
    "the right at the same size, so compare them part by part."
)
VISIBLE_TEXT = (
    "\n\nVISIBLE TEXT IN THE PHOTO (read once from the photo, letter by letter): reproduce every item below exactly as "
    "written here, letter by letter (keep unusual spellings), in the same place, colour, style and size, and keep all "
    "of it in every version of the module; never drop text that another version had.\n"
)

CHECKLIST = (
    "\n\nWHAT THE PHOTO SHOWS (a list made from the photo, most noticeable first): a viewer must find every item below on "
    "the model, in the right place and number, and recognize it at first glance. The photo itself decides when the list "
    "and the photo differ.\n"
)


def held_output(model: str, effort: str, edit: bool, tokens: float, cap: int) -> int:
    """How many output tokens to set aside for improving a module of this many tokens."""
    usual = budget.expected_output(model, cap)
    if model != s.SOL or effort not in s.HELD_REWRITE:
        return usual
    return min(usual, s.HELD_EDIT[effort] if edit else int(tokens) + s.HELD_REWRITE[effort])


def visible_output(reply: Any) -> int:
    """The output tokens of a reply without its hidden thinking."""
    details = getattr(reply.usage, "output_tokens_details", None)
    thinking = (getattr(details, "reasoning_tokens", None) or 0) if details is not None else 0
    return max(0, int(getattr(reply.usage, "output_tokens", None) or 0) - int(thinking))


def judge_notes(remarks: list[tuple[int, str]], kept_new: bool) -> str:
    """The judge's remarks for the next request. They call the versions Model 1 and 2, so say which one is current."""
    other = "the version before it" if kept_new else "a rewrite the judge rejected"
    lines = []
    for at, remark in remarks:
        if remark:
            current = 1 if (at == 0) != kept_new else 2
            place = f"from {s.JUDGE_ANGLES[at]}"
            lines.append(f"- {place}: Model {current} is the current module, Model {3 - current} is {other}. {remark}")
    return prompts.text("judge_notes").format(notes="\n".join(lines)) if lines else ""


def readable(text: object) -> bool:
    text = str(text).strip()
    return bool(text) and "illegible" not in text.lower() and not (text.startswith("[") and text.endswith("]"))


def letters(text: object) -> str:
    return "".join(str(text).split()).casefold()
