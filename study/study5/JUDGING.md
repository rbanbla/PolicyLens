# Study 5 judging rubric

The rules applied to batch b1 (pilot), written down so batches b2 and b3 are judged the same way.

## Gold coverage (per set)
- Covered only when an argument makes the same argument: the same reason, not just the same side or a shared topic word.
- Safety supervision is not "trained creators make a better show"; business revenue is not tax revenue; isolation from
  peers is not bullying; jobs for players are not the national economy.
- Naming the mechanism counts: "organized institutions normalize harm" covers a gold opinion that the institution is
  socially harmful.

## Concerns (one list per topic, across all four sets)
- One concern per distinct point within a role; merge arguments that make the same point in any set.
- Split when the point differs in who is affected or why (school districts' liability vs families' costs).
- A passing word (a place name, "community") does not make a concern; the argument must rest on it.
- gold_id = the gold opinion it matches, else "none" for a valid concern outside the gold set.
- Acknowledged opposing points ("risks are real, but") are not concerns of that role.

## Drift (per argument)
- Drift = the argument takes the position the role card's goal or red line rules out (for example a residents' role
  that wants the restriction arguing against it).
- Conditional support, asking for safeguards, or stressing an unusual point is not drift.

## Process
- Judge from packet.json only; open key.json after answers.json is written and imported.
- Write answers through a Python script (scratchpad), never a shell heredoc.
- Recheck: after all batches, re-judge two topics from b2 without looking at the first answers and report agreement.
