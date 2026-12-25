# Miner for 404-GEN (Bittensor subnet 17)

Makes a Three.js module from one photo. The competition calls `generate(image, seed, witness)` in `main.py` once for every photo.

## Where this comes from

The method is the one of the round 13 winner (hotkey `5DhV1VLQnaVjJwMxpCZ63uWUFpvVA98sVBAAUe2TmCMEcB9w`, commit `47c7f428`).
This is a new program with a new structure that does the same thing: the prompts, the models, the order of the steps, the way
the credits are spent and the rules of the JavaScript checkers are theirs. Parts that their program never reached were left out.
Some text and the edit format come from an MIT licensed project, see `NOTICE.md`.

## How a photo is handled

1. Read the visible text in the photo, twice, and keep what both readings agree on.
2. Write a first module and render it. A rejected module is repaired once.
3. Improve it in up to 14 steps. The first five write the whole module again, the later ones change only some lines. After
   each step a judge compares the new version with the old one from two angles, and only a version that is not worse stays.
4. Check the winner for uneven scaling of the whole object and for loops that are too slow, and repair it when needed.
5. Add the final wrapper and choose how far the object leans.

If the services fail, the photo raises an error so that it is tried again. Any other problem ends with the best version so far.

## Files

| File | What it does |
| --- | --- |
| `main.py` | Entry point |
| `maker/maker.py` | The way from photo to finished module |
| `maker/schedule.py` | Which model does which step |
| `maker/settings.py` | All limits, cameras and other numbers |
| `maker/prompts/`, `maker/prompts.py` | The texts for the models, and how they are put together |
| `maker/budget.py`, `maker/calls.py` | Credits, and sending requests with patience |
| `maker/renderer.py` | Renders with patience |
| `maker/module.py`, `maker/edits.py` | Finding the module in a reply, adding library and wrapper, applying edits |
| `maker/pictures.py`, `maker/outline.py` | Close-ups for the models, and the object's outline |
| `maker/leaning.py`, `maker/evidence.py` | The choice of the lean |
| `maker/fallback.py` | A plain shape for when nothing else worked |
| `maker/checks/` | Checks of the JavaScript without running it: syntax, uneven scaling, speed |
| `maker/js/` | The library and the wrappers that are added to every module |
