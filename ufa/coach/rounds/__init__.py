"""Coach v3 rounds: the measurement driver of ROUNDS-REGISTRATION.md section 17 and its tools.

Modules
  games       the 65 numbered games of section 15, the 59 measured ones, launch modes, families
  seeds       the block scheme of section 5 and the seed verification of section 5.3
  hashing     file and tree hashes (the F-CENSUS-C tree rule) and per process provenance
  builds      the hook only build audit and the per game build table (pin sheet input)
  evaluate3   the rules 3 evaluator, printed beside rules 1
  driver      plan, verify-seeds, name, run, report, status, dry-run, replay-proof
  supervisor  starts and pauses the round jobs by machine state only

Nothing here imports ``ufa.bugs`` itself. ``ufa.coach.acceptance`` (pinned) imports
``ufa.bugs.stream`` for two file name helpers, which loads the ``ufa.bugs`` package; that set
of modules is fixed and checked (see ``driver.BUGS_MODULES_VIA_ACCEPTANCE``).
"""
