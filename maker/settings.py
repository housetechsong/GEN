"""All numbers and names that steer the work, in one place."""

from __future__ import annotations

from renderer_client import RenderOptions

# Our own improvements. With all of them off, the miner does the same as the round 13 winner.
SURFACE_DETAIL = False  # the fourth rewrite works on surfaces and sees enlarged details; no clear gain on 8 photos yet
SMOOTH_BODIES = False  # a library function that melts simple parts into one skin; better tiger, worse bear, not proven
# Whole rewrites before the edits by FINISHER. The winner made 5, but the last three hardly helped.
FINISHER_FIRST_STEP = 2
SURFACE_EDIT = False  # the second edit by FINISHER works on surfaces and sees enlarged details
SHAPE_EDIT = False  # the first edit by FINISHER compares the shape and proportions of every main part with the photo
STRONG_DRAFT = False  # the first version by FINISHER instead of SOL
CHECKLIST = False  # list every part and mark of the photo first and show the list with every request for code
TWO_DRAFTS = False  # make two first versions and go on with the one that the judge finds closer
TALL_LEAN = 8  # degrees that a taller object standing on the ground may lean toward the viewer at the end, 0 = never
HIGH_CAMERA = (
    28  # a standing or low object leans by HIGH_LEAN when the photo looks down on it by this many degrees, 0 = off
)
HIGH_LEAN = 22
MIDDLE_CAMERA = (
    12  # from this many degrees up to HIGH_CAMERA a tall standing object may lean by any of MIDDLE_LEANS, 0 = off
)
MIDDLE_LEANS = (0, 8, 15, 22)
LEAN_LAST_CREDITS = True  # the last questions, about the lean, may use the credits up to budget.USABLE_HARD
HEAL_POINTS = True  # take broken points (NaN) out of a model; one of them stops the centring and scaling
LEFTOVER_EDITS = 2  # at most this many cheap edits by SOL after the last one by FINISHER that fits the credits

# Models
SOL = "gpt-6.2-sol"
CAREFUL = "gpt-6.2-astra"  # small careful edits in the long schedule
FINISHER = "gpt-6.3-astra"  # edits by line number in the short schedule

# Most output tokens that a request asks for
OUTPUT_BY_EFFORT = {"xhigh": 44000, "max": 64000}
OUTPUT_USUAL = 32768
OUTPUT_FINISHER = 22000
OUTPUT_CAREFUL = 8000
OUTPUT_READ_TEXT = 16384
OUTPUT_TAIL = 20000
OUTPUT_ASK = 2048  # one question to the comparing judge
OUTPUT_ASK_FINISHER = 1024
OUTPUT_ASK_TAIL = 2000
OUTPUT_LEAN = 4096
OUTPUT_CHECKLIST = 6000
OUTPUT_LEAN_LEAST = OUTPUT_LEAN // 2
OUTPUT_HARD_LIMIT = 46000  # nothing above this is ever sent
SMALLEST_REWRITE = 20000
SMALLEST_EDIT = 10000

# How much output is set aside for a rewrite by SOL, by effort
HELD_REWRITE = {"high": 8000, "xhigh": 20000, "max": 30000}  # on top of the module's own length
HELD_EDIT = {"high": 9000, "xhigh": 26000, "max": 26000}
# The next output cap follows the last output: SLOPE x tokens + MARGIN, at least FLOOR
CAP_SLOPE, CAP_MARGIN, CAP_FLOOR = 1.2, 6000, 12000

# Room for an edit by FINISHER
FINISHER_THINKING = 5500
FINISHER_NEED = 11500
FINISHER_LIGHT_NEED = 6000

# Expected size of later modules and edits
MODULE_GROWTH = 1.15
EDIT_SHARE_LEAST = 0.4
EDIT_SHARE_GUESS = 0.6
EDIT_TEXT_CHARS = 2533  # length of the text around the module in an edit request, used in estimates

# Request ids
ID_DRAFT = 1
ID_DRAFT_OTHER = 2
ID_DRAFT_STRONG = 3
ID_DRAFT_AGAIN = 50
ID_STEP = 100  # times the number of the step, counted from 1
ID_REPAIR = 5000
ID_RESEND = 7000
ID_JUDGE = 9000
ID_SPEED = 9770
ID_UNSTRETCH = (9790, 9791)
ID_FACE_ON = 9960
ID_LEAN = 9962
ID_STANDS = 9963
ID_TEXT_CHECK = 9984
ID_TEXT_READ = 9985
ID_CHECKLIST = 9986

# The comparing judge
JUDGE_ANGLES = ("slightly left of the front", "slightly right of the front")
JUDGE_DRAW = 0.7  # a new version may be this much worse and still replace the old one

# Validator limits
VERTEX_LIMIT = 250_000
VERTEX_GOAL = 240_000
SLOW_LOOPS_SHOWN = 4

# Renders: at most RENDER_CAP different ones, with some kept back for the last steps
RENDER_CAP = 76
ROOM_STEPS = 18
ROOM_PAINTED = 24
ROOM_LAST = 6
WALK_BACK_RENDERS = 4
LIGHTER_CHECKS = 24

# Waiting after a failure, in seconds
RENDER_WAITS = (5, 10, 20, 40, 60, 60)
RENDER_GATEWAY_WAITS = (5, 10, 15, 20)
RENDER_GATEWAY_CODES = (500, 502, 504)
RENDER_TIMEOUT_RETRIES = 2
RENDER_THROTTLE_RETRIES = 60
RENDER_GIVE_UPS = 4
CALL_TIMEOUT_TRIES = 6
CALL_OVERLOAD_WAITS = (5, 10, 15, 20)
CALL_DROP_WAITS = (5, 10, 20)
CALL_OVERLOAD_SIGNS = (
    "Unusable provider response", "Recorded witness capture failed", "currently overloaded", "server_is_overloaded", "HTTP 429",
    "Error code: 500", "Error code: 502", "Error code: 503", "Error code: 504", "Bad Gateway", "Gateway Timeout",
    "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504",
)  # fmt: skip
CALL_LOGIN_SIGNS = ("credential", "subscription")

# A flat object that the photo shows face-on
FLAT_HEIGHT = 0.21  # the draft lies: its height is under this share of its width
STANDING_HEIGHT = 0.5
FLAT_PHOTO_HEIGHT = 0.6

# Cameras
FRONT = RenderOptions(
    thetas=(30, 330, 0, 0), phis=(0, 0, 15, -30), img_size=1024, gap=0, bg_color="ffffff", lighting="neutral"
)
FRONT_HALF = RenderOptions(
    thetas=(30, 330, 0, 0), phis=(0, 0, 15, -30), img_size=512, gap=0, bg_color="ffffff", lighting="neutral"
)
AROUND = RenderOptions(lighting="neutral")
STRAIGHT = RenderOptions(thetas=(0,), phis=(0,), img_size=384, gap=0, bg_color="ffffff", lighting="neutral")
STRAIGHT_SIDE = RenderOptions(thetas=(90,), phis=(0,), img_size=384, gap=0, bg_color="ffffff", lighting="neutral")
FAR_PAIR = RenderOptions(
    thetas=(0, 90),
    phis=(0, 0),
    img_size=256,
    cam_radius=80.0,
    cam_fov_deg=0.93,
    gap=0,
    bg_color="ffffff",
    lighting="neutral",
)
