"""The hold types and how to identify them (#43): docs/hold_types.md, word for word.

Kept apart from hold_type.py, which imports PIL and the Anthropic SDK, so the
coaching worker can use the definitions alone. The backend container only
mounts backend/, so the doc's text lives here as well. CLAUDE.md: any change
to hold classification updates docs/hold_types.md in the same change (the
tests check the two match).
"""

#Order matters only for display; mirrors docs/hold_types.md.
HOLD_TYPES = ("jug", "crimp", "rail", "sloper", "pinch", "pocket", "macro", "jib", "volume", "other")

#One line each. Shown to the classifier and, for the picked holds' types, to
#the coaching LLM.
HOLD_TYPE_DEFINITIONS = {
    "jug": "Deep, positive hold you can wrap your whole hand round. Includes buckets and horns.",
    "crimp": "Small, hand-sized edge that only takes the finger pads.",
    "rail": "A long edge you can move your hands along, such as the edge of a roof. Covers \"edges\".",
    "sloper": "Rounded, with no positive edge. Held by friction and an open hand.",
    "pinch": "Gripped by squeezing between thumb and fingers.",
    "pocket": "A hole that takes 1–3 fingers.",
    "macro": "A very large hold, usually fibreglass, gripped directly, often in several places. It's a hold, not a volume.",
    "jib": "A tiny screw-on chip, only usable as a foot.",
    "volume": "A large shape bolted to the wall, with other holds bolted onto it. Not gripped as a hold itself.",
    "other": "Anything that isn't one of the types above (e.g. a feature with no clear grip type). Not for a hold that's just hard to tell: give that its most likely type.",
}

MACRO_VS_VOLUME = (
    "if you would grip it, it's a macro. If holds are bolted onto it and you climb on those, it's a volume."
)
