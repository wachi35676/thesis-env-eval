# Test bed of 33 open source FPS games with known bugs

This repository is the test bed of the thesis. It lets a testing agent play 33 open source first person shooters in which the bugs are known, so agents can be compared on the same games and bugs. It holds one adapter for each game, the bug patches, the watchers that report the bugs, and the data of the search for the games. The agent that plays the games, the runs and the results are in a second repository, [core-reflex](https://github.com/wachi35676/core-reflex).

## Folders

| Place | What is in it |
|---|---|
| `games.csv` | The 33 games of the thesis, the bug list of each, its checksum and the number of bugs |
| `ufa/adapters/<game>/` | The adapter of one game: start the game, send controls, read the state |
| `ufa/adapters/<game>/hook/` | The change that connects the game to the adapter |
| `ufa/adapters/<game>/bugs/` | The planted bugs of one thesis game: the bug list with its patches, and the code that watches them |
| `ufa/adapters/<game>/bugs/build/` | For some games, the scripts and sources that build the patched game, and helpers of the play programs |
| `ufa/bugs/` | The common tool that applies, removes and checks bug patches |
| `ufa/coach/` | The rules of the coach. core-reflex has the same files in `coach/` |
| `ufa/r1f/`, `ufa/reflex/`, `ufa/pilot/` | Common code for starting a game and playing an episode |
| `ufa/tests/`, `ufa/bugs/tests/` | Tests that need no game |
| `game-search/` | The records of the game search: every screened project, the reasons, and the games kept |

`ufa` is a Python package, and the runs import it by this name, so its folders keep their names. The other files directly in `ufa/` are the common adapter code. `contract_1_4.py` defines what every adapter must offer, and `humanlike.py` with `humanlike_v1_1.py` limits what an agent can see and how fast it can turn.

The folder `ufa/adapters/` also has the adapters of games that work but are not among the 33. Their bugs are left out.

## Set up a game

1. **Get the game.** Download and install the game from its own project, in the version that the thesis lists. Work on a copy, so the original stays as released.
2. **Connect it to its adapter.** Add the change in `ufa/adapters/<game>/hook/` to the copy. Most games have a script for this there, such as `apply.py`, `apply_hook.py` or `apply.sh`. Games written in C or C++ must then be built again.
3. **Set the paths.** Change the folder paths in the adapter and in the bug list of the game to your own.
4. **Install the Python packages** with `pip install -r requirements.txt`.
5. **Add the bugs** with the command under "A bug list" below. The bugs stay off until they are switched on.
6. **Play.** Start the game through its adapter and give it the ids of the bugs to switch on, by default in the setting `ufa_bugs`. Any agent that follows `ufa/contract_1_4.py` can then play, and the watchers report each bug it finds.

The agents of the thesis are in [core-reflex](https://github.com/wachi35676/core-reflex).

## A bug list

`games.csv` names the bug list of each game. Each entry under `causes` is one bug. It has a title, the published bug type it follows, the condition that must be met first (`gate`), the sign of the bug (`oracle`) and the `patch`. A patch names a file of the game, a line to look for, and the lines to add before or after it. The shared lines of all bugs of a game are under `support`. A bug does nothing until it is switched on.

```
python -m ufa.bugs apply --spec ufa/adapters/openfire/bugs/armed_set-refill-2026-12-14.json
```

`python -m ufa.bugs --help` lists the other commands. The game must be installed first, and the folder paths in the list must be changed to your own, since they are the paths of the computer that played the runs.

A bug folder can hold more than one list. The one in `games.csv` was used for the runs, and the programs that score the runs read the others. The 1,553 bugs of the thesis and the kind of each one are in `results/all-bugs/bug-kinds.csv` of core-reflex. The counted columns in `games.csv` are those of the run plan.

## Run the tests

```
pip install -r requirements.txt
python -m pytest ufa/tests ufa/bugs/tests
```

`ufa/tests/test_published_bugs.py` checks that the bug list of each of the 33 games has the checksum that the runner recorded for the runs.

## What is not here

This is a cleaned extract of the working repository, in which logs, working notes and earlier experiments that the thesis does not use are left out. The games are not included, since each is free from its own project. The table in the thesis gives the version of each game. Commit ids inside files and commit messages can refer to the working repository.
