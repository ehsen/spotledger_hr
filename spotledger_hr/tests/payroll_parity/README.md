# Payroll parity and scenario tests (replica only)

Run inside the backend container from the `sites` folder. Nothing is saved: every script rolls back.

    # 1. Recalculate posted slips with the current code and diff against what was posted
    ../env/bin/python baseline.py bfi.local 2026-09-01 2026-09-30 /tmp/new_2026_09.csv
    # 2. Pay sheet, overrides, salary change, exit/rejoin, posting scenarios
    ../env/bin/python scenarios.py bfi.local
    # 3. Department transfers: mid-month split, blocks, undo, cost-centre booking on the accrual JV
    ../env/bin/python transfer_scenarios.py bfi.local

`baseline.py` treats advance deductions as pending even when already linked to a posted slip (otherwise a
posted month would read as zero advances). Expected result: zero differences for July to September 2026.
