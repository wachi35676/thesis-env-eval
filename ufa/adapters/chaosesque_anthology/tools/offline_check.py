import json, sys, re, subprocess
sys.path.insert(0, r"C:\Users\wasif\Documents\GitHub\thesis-env-eval")
from ufa.adapters.chaosesque_anthology.adapter import ChaosEsqueAdapter
from ufa.base import run_wsl
from ufa.contract import Action
ad = ChaosEsqueAdapter()
try:
    ad.launch(1, {"log_path": r"D:\fps-slr\adapters\work\R61943\dev\game5.log",
                  "wrap": ["strace", "-f", "-qq", "-e", "trace=connect,sendto,sendmsg", "-o", "/tmp/ufa-R61943-strace.txt"],
                  "mode": "fraglimit_override 0; timelimit_override 1; g_warmup 0; g_start_weapon_shotgun 1"})
    obs = ad.reset(7)
    print(obs["extra"]["weapon_id"], obs["self"]["weapon"], obs["extra"]["sv_time"])
    seen = [obs["self"]["weapon"]]
    obs, _ = ad.step(Action(next_weapon=1))
    for i in range(30):
        obs, _ = ad.step(Action())
        seen.append(obs["self"]["weapon"])
    print("next_weapon sequence", sorted(set(map(str, seen))))
    n = 0; ends = []
    for i in range(700):
        obs, ev = ad.step(Action(move=1, turn=1 if i % 9 == 0 else 0, jump=int(not obs["self"]["alive"] and i % 2)))
        n += 1
        ends += [e for e in ev if e["type"] in ("round_end",)]
        if obs["episode"]["done"]:
            break
    print("steps", n, obs["episode"], ends, obs["extra"]["sv_time"])
    obs = ad.reset(8)
    print("after reset", obs["self"]["alive"], obs["extra"]["sv_time"])
    for i in range(5):
        obs, _ = ad.step(Action(move=1))
    print(obs["self"]["pos"], obs["self"]["vel"])
finally:
    ad.close()
r = run_wsl("grep -v 'AF_UNIX\\|AF_NETLINK' /tmp/ufa-R61943-strace.txt | grep -oE 'connect\\(.*|sendto\\([0-9]+, .{0,0}|sin_addr=inet_addr\\(\"[0-9.]+\"\\)|sin_port=htons\\([0-9]+\\)' | sort | uniq -c | sort -rn | head -30; wc -l /tmp/ufa-R61943-strace.txt; rm -f /tmp/ufa-R61943-strace.txt", timeout=60)
print(r.stdout[-2500:])
