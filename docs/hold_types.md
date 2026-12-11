# Hold types

The hold types the app recognises, and how to tell them apart. It's used for labelling, the classifier prompt and the app's labels.

**Keep this up to date:** any change to hold classification (types, names, rules) updates this table in the same change.

| Type | How to identify it |
|---|---|
| Jug | Deep, positive hold you can wrap your whole hand round. Includes buckets and horns. |
| Crimp | A short edge, hand-sized or smaller, that only takes the finger pads. An edge too short to move your hands along. |
| Rail | A long edge you can move your hands along, such as the edge of a roof. A short edge is a crimp. |
| Sloper | Rounded, with no positive edge. Held by friction and an open hand. |
| Pinch | Gripped by squeezing between thumb and fingers. |
| Pocket | A hole that takes 1–3 fingers. |
| Macro | A big hold whose use is ambiguous: it may be gripped in several places, mounted, or moved round using all its faces. Usually fibreglass. It's a hold, not a volume. |
| Jib | A small hold, generally with no grip surface, used by pushing against it with body position. Includes tiny screw-on chips. |
| Volume | A large shape bolted to the wall, with other holds bolted onto it. Not gripped as a hold itself. |
| ? (failed) | Classification failed, even after a retry (rare, e.g. an API outage). No type is shown. |

**As mounted:** the type is the grip a hand would use on the hold as it's bolted to the wall, not the shape of the plastic. A pinch turned so it climbs like a jug is a jug, with pinch as the second type if it can still be pinched. Only a change of grip changes the type; a change of pull direction is the hold's facing (an upside-down jug is a jug facing down). Whether the route uses it as a foothold doesn't change its type.

**Macro vs volume:** if you would grip it, it's a macro. If holds are bolted onto it and you climb on those, it's a volume.

**Second type:** a hold that is genuinely two types (for example a sloping pinch) gets both: the main type first, the second as `type2`.

**Low confidence:** every hold gets its most likely type, even when it's hard to tell from the photo. The classifier also gives a confidence (0–1), and a type below 0.5 is a guess, so coaching is told to treat it with care. There's no "unsure" answer.

## Facing

Which way the hold's usable side faces, as mounted. You pull the opposite way.

| Facing | How to identify it |
|---|---|
| Up | The usable side faces up: pulled down, the usual way. |
| Up-right | The usable side faces up and to the right (about 2 o'clock): pulled down and to the left. |
| Right | The usable side faces right: a sidepull or a gaston, depending on the hand. |
| Down-right | The usable side faces down and to the right: an undercling pulled up and to the left. |
| Down | The usable side faces down: an undercling, pulled up. |
| Down-left | The usable side faces down and to the left: an undercling pulled up and to the right. |
| Left | The usable side faces left: a sidepull or a gaston, depending on the hand. |
| Up-left | The usable side faces up and to the left (about 10 o'clock): pulled down and to the right. |
| None | No single direction: usable equally from several sides. A macro or a volume is always none. |

**In between:** a hold that faces between two of these directions gets the nearest one.

**Volumes:** always none. A volume's faces point many ways, and the holds bolted onto it carry the direction.

**Macros:** always none. A macro's use is too ambiguous for one direction.

**Pinches:** a pinch gets an axis instead of a direction: vertical or horizontal. A diagonal pinch gets the nearer axis.

| Pinch axis | How to identify it |
|---|---|
| Vertical | The two squeezed sides are the top and the bottom. |
| Horizontal | The two squeezed sides are the left and the right. |

**Turned (labelling only):** tick it when the hold's type as mounted isn't the type its shape alone would suggest (for example a pinch turned so it climbs like a jug). The eval reports these holds separately.

**Covered elsewhere, not types:** positive or incut (#45); size (#46); whether it's a foothold on this route (#47).
