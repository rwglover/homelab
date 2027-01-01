"""Subnetting questions for the Network+ drill. Answers come from Python's ipaddress module."""

from __future__ import annotations

import ipaddress
import random


def _network(rng: random.Random, low: int = 17, high: int = 30) -> ipaddress.IPv4Network:
    prefix = rng.randint(low, high)
    first = rng.choice(["10", "172", "192"])
    second = {"10": rng.randint(0, 255), "172": rng.randint(16, 31), "192": 168}[first]
    host = f"{first}.{second}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"
    return ipaddress.ip_network(f"{host}/{prefix}", strict=False)


def _block(net: ipaddress.IPv4Network) -> str:
    """The "magic number" way to see it."""
    octet = (net.prefixlen - 1) // 8
    size = 2 ** (8 * (octet + 1) - net.prefixlen)
    place = ["first", "second", "third", "fourth"][octet]
    return f"/{net.prefixlen} is {net.netmask}, so blocks go up by {size} in the {place} octet."


def question(rng: random.Random | None = None) -> dict:
    rng = rng or random.Random()  # noqa: S311 (a quiz, not a secret)
    kind = rng.choice(["network", "broadcast", "last", "mask", "hosts", "fit"])
    net = _network(rng)
    host = net[rng.randint(1, net.num_addresses - 2)]
    step = net.num_addresses

    if kind in ("network", "broadcast", "last"):
        pick = {
            "network": ("Which network is", lambda n: n.network_address),
            "broadcast": ("What is the broadcast address for", lambda n: n.broadcast_address),
            "last": ("What is the last usable host for", lambda n: n.broadcast_address - 1),
        }
        words, take = pick[kind]
        ask = f"{words} {host}/{net.prefixlen}{' in' if kind == 'network' else ''}?"
        right = str(take(net))
        near = [int(take(net)) + d for d in (step, -step, step // 2, -step // 2, 2 * step, 1)]
        wrong = [str(ipaddress.ip_address(n)) for n in near]
        why = f"{_block(net)} This one runs from {net[0]} to {net[-1]}."
    elif kind == "mask":
        ask, right = f"What is the subnet mask for /{net.prefixlen}?", str(net.netmask)
        wrong = [
            str(ipaddress.ip_network(f"0.0.0.0/{net.prefixlen + d}").netmask)
            for d in (1, -1, 2, -2)
        ]
        why = f"{net.prefixlen} one-bits from the left. {_block(net)}"
    elif kind == "hosts":
        ask, right = f"How many usable hosts fit in a /{net.prefixlen}?", f"{step - 2:,}"
        wrong = [f"{n:,}" for n in (step, step * 2 - 2, step // 2 - 2, step - 1) if n > 0]
        bits = 32 - net.prefixlen
        why = f"{bits} host bits give {step:,} addresses. Take away network and broadcast."
    else:
        need = rng.randint(step // 2 - 1, step - 2)
        ask, right = f"What is the smallest subnet for {need:,} hosts?", f"/{net.prefixlen}"
        wrong = [f"/{net.prefixlen + d}" for d in (1, -1, -2, 2)]
        half = net.prefixlen + 1
        why = f"A /{net.prefixlen} holds {step - 2:,}. A /{half} only holds {step // 2 - 2:,}."

    wrong = [w for w in dict.fromkeys(wrong) if w != right]
    choices = [right, *wrong[:3]]
    rng.shuffle(choices)
    return {"ask": ask, "choices": choices, "answer": choices.index(right), "why": why}
