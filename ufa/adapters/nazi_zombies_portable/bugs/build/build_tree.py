"""Build one QuakeC tree (the {tree} of the spec build command) with build_qc_bugs.sh in WSL. The tag is the tree folder name."""
import os, subprocess, sys
tree = os.path.abspath(sys.argv[1]).replace("\\", "/")
tag = os.path.basename(tree.rstrip("/"))
assert tree[1:3] == ":/", tree
wsl_tree = "/mnt/" + tree[0].lower() + tree[2:]
script = "/mnt/d/wt/bugs-nazi_zombies_portable/bugs-work/build_qc_bugs.sh"
env = dict(os.environ, MSYS_NO_PATHCONV="1")
r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--", "bash", script, wsl_tree, tag], env=env)
sys.exit(r.returncode)
