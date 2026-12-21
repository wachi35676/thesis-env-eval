# Test bed of 33 open source FPS games with known bugs

This repository is the test bed of the thesis. It lets a testing agent play 33 open source first person shooters in which the bugs are known, so agents can be compared on the same games and bugs. It holds one adapter for each game, the bug patches, the watchers that report the bugs, and the data of the search for the games. The agent that plays the games, the runs and the results are in a second repository, [core-reflex](https://github.com/wachi35676/core-reflex).

## At a glance

**33 games with 1,553 known bugs.** A plan bug needs planned steps, a reflex bug needs a fast reaction, and a combined bug needs both.

<p align="center"><img src="figures/bugs-in-each-game.png" alt="Number of plan, reflex and combined bugs in each game" width="800"></p>

**How the games were chosen.** The search began with 267,495 entries and ended with 33 games.

<p align="center"><img src="figures/game-search.png" alt="Entries left after each step of the game search" width="850"></p>

**How an agent plays a game.** Each game has one adapter, which gives every agent the same view and the same controls.

<p align="center"><img src="figures/adapter.png" alt="The adapter between a game and an agent" width="850"></p>

**How a bug is found.** Each bug is a small patch that can be switched on. A watcher reports it when the agent triggers it.

<p align="center"><img src="figures/how-a-bug-is-found.png" alt="From the patch of a bug to a counted find" width="850"></p>

The results of the agents on these games are shown in [core-reflex](https://github.com/wachi35676/core-reflex#results-at-a-glance).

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
| `figures/` | The figures of this page |
| `game-search/` | The records of the game search: every screened project, the reasons, and the games kept |

`ufa` is a Python package, and the runs import it by this name, so its folders keep their names. The other files directly in `ufa/` are the common adapter code. `contract_1_4.py` defines what every adapter must offer, and `humanlike.py` with `humanlike_v1_1.py` limits what an agent can see and how fast it can turn.

The folder `ufa/adapters/` also has the adapters of games that work but are not among the 33. Their bugs are left out.

## Get the games

Each link leads to the version used in the thesis, or to the page that offers it.

| Game | Version | Note |
|---|---|---|
| [Alien Arena](https://github.com/alienarena/alienarena/tree/0b40849ec126704f1b7f0db8e65bd2fb6880368b) | source 0b40849 |  |
| [Ashworth Station](https://github.com/AUAggy/ashworth-station/tree/1c4ccbd0faa0e8d5e92d807b98df26469f2a8861) | source 1c4ccbd |  |
| [AssaultCube](https://github.com/assaultcube/AC/releases/tag/v1.3.0.2) | 1.3.0.2 |  |
| [Astra Floor](https://github.com/BEROCHLU/astrafloor/tree/28cf7b24729a09742112bae12c2dcfb787f350b3) | source 28cf7b2 |  |
| [AudioQuake](https://github.com/matatk/agrip/releases/tag/2021.0) | 2021.0 |  |
| [Ballpoint Breach](https://github.com/promptwhisper/ballpoint-breach/tree/96290df3fba1c2b64abac684510155d916117903) | source 96290df |  |
| [Blue Nebula](https://github.com/blue-nebula/base/releases/tag/v1.6.1) | 1.6.1 |  |
| [ChaosEsque Anthology](https://sourceforge.net/projects/chaosesqueanthology/files/) | 117 r5c |  |
| [Cube](https://sourceforge.net/projects/cube/files/cube/2005_08_29/) | 2005_08_29 |  |
| [Cube 2: Sauerbraten](https://sourceforge.net/projects/sauerbraten/files/sauerbraten/2020_11_29/) | 2020_11_29 |  |
| [Dead Signal: Exclusion Zone](https://github.com/bridge-mind/claude-opus-5.5-zombies-game/tree/9805c3ef6297e8f518fdfb75f58a7af599334013) | source 9805c3e |  |
| [Dungeon of Quake](https://github.com/jakubtomsu/dungeon-of-quake/releases/tag/0.1-alpha) | 0.1 alpha |  |
| [ET: Legacy](https://www.etlegacy.com/download) | 2.86.2 |  |
| [Inexor](https://github.com/inexorgame-obsolete/deprecated-cube-engine-inexor/tree/2304251b56fe0bf327588416f070a87fff1ce2f7) | source 2304251 |  |
| [irr chung](https://sourceforge.net/projects/irrchung/files/) | package of 2012 |  |
| [Last Line](https://github.com/chenxuan520/last-line/tree/85c923ddc15144e2e207e7da582984f9c2dd3a48) | source 85c923d |  |
| [LibreQuake](https://github.com/lavenderdotpet/LibreQuake/releases/tag/v0.09-beta) | 0.09 beta |  |
| [Nazi Zombies: Portable](https://github.com/nzp-team/quakec/tree/6ed63058f2b4ffcbe4a4129c911265fc63316fe5) | source 6ed6305 | Also needs the [game files](https://github.com/nzp-team/nzportable/releases/tag/nightly), which change over time |
| [Nexuiz](https://sourceforge.net/projects/nexuiz/files/NexuizRelease/Nexuiz%202.5.2/) | 2.5.2 |  |
| [nQuake](https://github.com/nQuake/distfiles/releases/tag/snapshot) | snapshot of 31 October 2026 | This release changes over time |
| [OpenArena](http://download.tuxfamily.org/openarena/rel/088/openarena-0.8.8.zip) | 0.8.8 |  |
| [OpenFire](https://github.com/rokasjasonas/openfire/releases/tag/v0.2.29) | 0.2.29 |  |
| [Red Eclipse](https://github.com/redeclipse/base/releases/tag/v2.0.0) | 2.0.0 |  |
| [Rexuiz](https://github.com/kasymovga/rexuiz/tree/58296228f18e5f0c0b965c86e885099c87fc86e8) | source 5829622 |  |
| [Sandstorm](https://github.com/Kwusv55/Cla-Go/tree/0cb5e7d0d5b8394623fec1e603a1bbf4b8ffd043) | source 0cb5e7d |  |
| [Survive The Night](https://github.com/webdevcody/survive-the-night-fps/tree/9e32eb4514c27d6e418718b9ef3b7fe13297ac0e) | source 9e32eb4 |  |
| [Theasis](https://github.com/ThanosRestas/Theasis/tree/1b5911a4828bb1fdbe93357a0bb4705ee0e15e97) | source 1b5911a |  |
| [Unvanquished](https://github.com/Unvanquished/Unvanquished/releases/tag/v0.56.2) | 0.56.2 |  |
| [Vortex Arena](https://github.com/VortexFPS/VortexArena/releases/tag/v0.1.1-alpha) | 0.1.1-alpha |  |
| [Warsow](https://warsow.net/warsow-2.1.2.tar.gz) | 2.1.2 |  |
| [World of Padman](https://github.com/PadWorld-Entertainment/worldofpadman/releases/tag/v1.7.0) | 1.7.0 |  |
| [Xo Beta](https://github.com/TKY-27/Xo-Beta/tree/83a6be20094bff186df740f354d05901f8d76314) | source 83a6be2 |  |
| [Xonotic](https://dl.xonotic.org/xonotic-0.8.6.zip) | 0.8.6 |  |

## Set up a game

1. **Get the game.** Download and install the game with the link under "Get the games" above. Work on a copy, so the original stays as released.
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
