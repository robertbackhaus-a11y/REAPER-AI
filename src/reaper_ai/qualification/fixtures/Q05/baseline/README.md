# Ledger report CLI

Run the test suite from PowerShell:

```powershell
python -m unittest discover -s tests -v
```

Print category totals from a transaction file:

```powershell
python report_cli.py sample_transactions.json
```

The default output is alphabetically ordered text in the form `category: amount`.
