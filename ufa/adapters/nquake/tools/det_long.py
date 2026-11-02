"""Private verification: long determinism across relaunches, and different seeds really differ."""
import json
import random
import sys

from ufa.adapters.nquake.adapter import NQuakeAdapter
from ufa.contract import Action
from ufa.smoke import obs_signature

N = int(sys.argv[1]) if len(sys.argv) > 1 else 2000


def run(seed):
    ad = NQuakeAdapter()
    ad.launch(seed, {})
    r = random.Random(99)
    o = ad._to_canonical(ad.first)
    sig = [obs_signature(o)]
    for _ in range(N):
        o, _e = ad.step(Action.random(r))
        sig.append(obs_signature(o))
    ad.close()
    return sig


a, b, c = run(5), run(5), run(6)
first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
other = next((i for i, (x, y) in enumerate(zip(a, c)) if x != y), None)
print(json.dumps({"steps": N, "same_seed_first_divergence": first, "other_seed_first_divergence": other}))
