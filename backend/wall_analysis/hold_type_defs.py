"""The hold types and how to identify them (#43): docs/hold_types.md, word for word.

Kept apart from hold_type.py, which imports PIL and the Anthropic SDK, so the
coaching worker can use the definitions alone. The backend container only
mounts backend/, so the doc's text lives here as well. Any change to hold
classification updates docs/hold_types.md in the same change (spec
Decisions; the tests check the two match).
"""

#Order matters only for display; mirrors docs/hold_types.md.
HOLD_TYPES = ("jug", "crimp", "rail", "sloper", "pinch", "pocket", "macro", "jib", "volume", "other")

#One line each. Shown to the classifier and, for the picked holds' types, to
#the coaching LLM.
HOLD_TYPE_DEFINITIONS = {
    "jug": "Deep, positive hold you can wrap your whole hand round. Includes buckets and horns.",
    "crimp": "A short edge, hand-sized or smaller, that only takes the finger pads. An edge too short to move your hands along.",
    "rail": "A long edge you can move your hands along, such as the edge of a roof. A short edge is a crimp.",
    "sloper": "Rounded, with no positive edge. Held by friction and an open hand.",
    "pinch": "Gripped by squeezing between thumb and fingers.",
    "pocket": "A hole that takes 1–3 fingers.",
    "macro": "A big hold with no single use or grip: it can be held in several ways and places, so it's ambiguous. Usually fibreglass. It's a hold, not a volume.",
    "jib": "A small hold, generally with no grip surface, used by pushing against it with body position (usually as a foot). Includes tiny screw-on chips.",
    "volume": "A large shape bolted to the wall, with other holds bolted onto it. Not gripped as a hold itself.",
    "other": "Anything that isn't one of the types above (e.g. a feature with no clear grip type).",
}

MACRO_VS_VOLUME = (
    "if you would grip it, it's a macro. If holds are bolted onto it and you climb on those, it's a volume."
)

AS_MOUNTED = (
    "the type is the grip a hand would use on the hold as it's bolted to the wall, not the shape of the plastic. "
    "A pinch turned so it climbs like a jug is a jug, with pinch as the second type if it can still be pinched. "
    "Only a change of grip changes the type; a change of pull direction is the hold's facing (an upside-down jug "
    "is a jug facing down). Whether the route uses it as a foothold doesn't change its type."
)

#Which way the usable side faces (spec Decisions, "Type as mounted, then facing";
#8 directions, human 2026-12-06). The eight directions run clockwise from up in
#45-degree steps, so two facings' index difference mod 8 is how many steps apart they are.
FACINGS = ("up", "up-right", "right", "down-right", "down", "down-left", "left", "up-left", "none")

FACING_DEFINITIONS = {
    "up": "The usable side faces up: pulled down, the usual way.",
    "up-right": "The usable side faces up and to the right (about 1:30 on a clock): pulled down and to the left.",
    "right": "The usable side faces right: a sidepull or a gaston, depending on the hand.",
    "down-right": "The usable side faces down and to the right: an undercling pulled up and to the left.",
    "down": "The usable side faces down: an undercling, pulled up.",
    "down-left": "The usable side faces down and to the left: an undercling pulled up and to the right.",
    "left": "The usable side faces left: a sidepull or a gaston, depending on the hand.",
    "up-left": "The usable side faces up and to the left (about 10:30 on a clock): pulled down and to the right.",
    "none": "No single direction: usable from several sides (most pinches and macros) or only stood on (jibs). "
            "A volume is always none.",
}

FACING_BETWEEN = "a hold that faces between two of these directions gets the nearest one."

FACING_VOLUMES = "always none. A volume's faces point many ways, and the holds bolted onto it carry the direction."
