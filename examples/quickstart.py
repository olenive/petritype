"""The README Quickstart, executable.

This is the single source for that snippet: CI runs this file from a base install
(pydantic only), and the post-publish smoke test fetches and runs it against the
artifact on PyPI. Keep it identical to the ``## Quickstart`` block in README.md --
if you change one, change the other.

The assertions deliberately do not sort: the printed order is part of what the
README documents, so an ordering regression must fail here.
"""

import asyncio
from petritype import Arcs, NetOperations, Place, Transition

# 1. Define your types and functions
def double(x: int) -> int:
    return x * 2

# 2. Build the net: a transition declares its arcs, each input named by its function's argument
net = NetOperations.build([
    Place('Input', int, [1, 2, 3]),
    Transition('Double', double, inputs=[Arcs.take('x', 'Input')], outputs=[Arcs.output('doubled', 'Output')]),
    Place('Output', int),
])

# 3. Fire: each call launches the net's choice and, with wait, lands it
async def fire_until_rest() -> int:
    fired = 0
    while await NetOperations.fire(net, wait=True):
        fired += 1
    return fired

fired = asyncio.run(fire_until_rest())

print(net.place('Output').tokens)  # [2, 4, 6]

assert net.place('Output').tokens == [2, 4, 6], net.place('Output').tokens
assert fired == 3, fired
print("quickstart OK")
