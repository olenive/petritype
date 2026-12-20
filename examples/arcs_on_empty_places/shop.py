"""The shop: orders priced with whatever promotions are running.

The conformance net ``shop`` of PROTOCOL.md §11, hosted ``"24/7"``: it waits for orders and
never stops on its own. An ``Order`` is a basket with a subtotal and a shipping charge; a
``Promotion`` takes a percentage off, takes an amount off orders over a minimum, or makes
shipping free. ``Price Order`` takes the front order and **surveys** ``Promotions``
(``Arcs.read(..., list_of="all")``): it is handed every promotion running, oldest first, zero
or more, and they keep running. An empty ``Promotions`` does not hold it back, since a shop
with no promotion running still sells things; with an arc that needs a token it would need
an "empty twin" guarded on the place being empty.

It gives its result along two arcs by name: a ``Receipt`` into ``Priced``, and one ``Saving``
per promotion that applies into ``Savings``, so none when nothing applies. Each saving is
worked out on the order as it stands, independently of the others, and a receipt never
comes to less than nothing. Amounts are whole pence.

The seed is empty everywhere; orders and promotions come in from outside, at the net's two
ports, ``Orders`` and ``Promotions``: the net is encapsulated, as every net not declared
exposed is, so from outside it takes tokens only there.

The arc that *takes* every token, zero or more (a reset arc, ``Arcs.take(..., list_of="all")``),
has its own example beside this one, the traffic light (``traffic_light.py``).

Run it to see the example day::

    uv run python examples/arcs_on_empty_places/shop.py

The notebook beside it runs this net: switch promotions on and off, place orders and watch
each one priced::

    uv run --extra examples marimo edit examples/arcs_on_empty_places/shop_day.py
"""

from __future__ import annotations

import asyncio

from pydantic import BaseModel, ConfigDict

from petritype import Results, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NestedNets,
    NetCheck,
    NetOperations,
    Place,
    Transition,
)


def money(pence: int) -> str:
    """Whole pence as pounds: ``1250`` is ``£12.50``."""
    return f"£{pence // 100}.{pence % 100:02d}"


# --- tokens -----------------------------------------------------------------------------------


class Order(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    basket: str
    subtotal: int  # pence
    shipping: int  # pence


class Promotion(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    percent_off: int = 0
    amount_off: int = 0  # pence
    minimum: int = 0  # pence: the subtotal an order needs before the promotion applies
    free_shipping: bool = False

    def saving(self, order: Order) -> int:
        """What this promotion takes off ``order``, in pence; 0 where it does not apply."""
        if order.subtotal < self.minimum:
            return 0
        if self.free_shipping:
            return order.shipping
        return order.subtotal * self.percent_off // 100 + self.amount_off


class Saving(BaseModel):
    """What one promotion took off one order."""

    model_config = ConfigDict(frozen=True)

    order: int  # the order's number
    promotion: str
    amount: int  # pence


class Receipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    order: Order
    savings: tuple[Saving, ...]
    total: int  # pence

    @property
    def saved(self) -> int:
        return sum(saving.amount for saving in self.savings)


# The promotions the shop knows how to run, and what it sells.
PROMOTIONS = (
    Promotion(name="10% off", percent_off=10),
    Promotion(name="£5 off orders over £30", amount_off=500, minimum=3000),
    Promotion(name="Free shipping", free_shipping=True),
)
BASKETS = {"Tea for two": 1200, "Teapot": 2800, "Hamper": 4500}
SHIPPING = 450


def promotion(name: str) -> Promotion:
    return next(p for p in PROMOTIONS if p.name == name)


def order(number: int, basket: str) -> Order:
    return Order(number=number, basket=basket, subtotal=BASKETS[basket], shipping=SHIPPING)


# --- the transition function ------------------------------------------------------------------


def price_order(order: Order, promotions: list[Promotion]) -> Results:
    """The front order and every promotion running, oldest first, possibly none: a
    receipt into ``Priced`` and what each promotion that applies took off into
    ``Savings``, none when nothing applies. The promotions stay running."""
    savings = tuple(
        Saving(order=order.number, promotion=p.name, amount=p.saving(order)) for p in promotions if p.saving(order) > 0
    )
    total = max(0, order.subtotal + order.shipping - sum(s.amount for s in savings))
    return Results(priced=Receipt(order=order, savings=savings, total=total), savings=list(savings))


# --- the net ----------------------------------------------------------------------------------


def build_shop(record_events: bool = True) -> Net:
    return NetOperations.build([
        Place("Orders", Order, port=True),
        Place("Promotions", Promotion, port=True),
        Place("Priced", Receipt),
        Place("Savings", Saving),
        # An order is priced with whatever promotions are running, none included.
        Transition(
            "Price Order", price_order,
            inputs=[Arcs.take("order", "Orders"), Arcs.read("promotions", "Promotions", list_of="all")],
            outputs=[Arcs.output("priced", "Priced"), Arcs.output("savings", "Savings", at_least=0, at_most="any")],
        ),
    ], record_events=record_events)


@petri_net(name="shop", description="Price orders with whatever promotions are running", mode="24/7")
def shop() -> Net:
    return build_shop()


# --- the example day --------------------------------------------------------------------------

# What is put in before each firing: an order with nothing running, then three promotions
# and a second order, which two of them apply to (the script of ``07_shop.json``).
SCRIPT = (
    {"Orders": [order(1, "Tea for two")]},
    {"Promotions": list(PROMOTIONS), "Orders": [order(2, "Teapot")]},
)


def put(net: Net, tokens: dict[str, list]) -> None:
    """Put tokens into ports, with fresh ids, as an ``inject`` does."""
    for place, values in tokens.items():
        NestedNets.put(net, place, list(values))


def enabled(net: Net) -> list[str]:
    """The transitions that could fire now, in declaration order."""
    place_nodes, incoming, read = NetOperations.maps(net)
    return [
        transition.name for transition in net.transitions
        if NetCheck.transition_is_enabled(transition, net, incoming, place_nodes, read)
    ]


def step(net: Net) -> int:
    """Fire one transition, the net's choice, and land it; how many fired (0 or 1). A
    firing that fails raises its ``TransitionFailedError``."""
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    if firing is None:
        return 0
    if firing.outcome is not None and firing.outcome.error is not None:
        raise firing.outcome.error
    return 1


def describe(receipt: Receipt) -> str:
    """A receipt in one line."""
    o = receipt.order
    lines = ", ".join(f"{s.promotion} −{money(s.amount)}" for s in receipt.savings) or "no promotion"
    return (
        f"Order {o.number} ({o.basket} {money(o.subtotal)} + {money(o.shipping)} shipping): {lines}; "
        f"total {money(receipt.total)}"
    )


def main() -> None:
    net = build_shop(record_events=False)
    for tokens in SCRIPT:
        put(net, tokens)
        step(net)
        print(f"{net.last_landed}: running {[p.name for p in net.place('Promotions').tokens]}")
    for receipt in net.place("Priced").tokens:
        print(describe(receipt))
    print(f"savings: {[(s.order, s.promotion, money(s.amount)) for s in net.place('Savings').tokens]}")
    print(f"then nothing is enabled: {enabled(net)}, a step fires {step(net)}")


if __name__ == "__main__":
    main()
