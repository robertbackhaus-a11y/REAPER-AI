# Ledger report CLI

Run the test suite from PowerShell:

```powershell
python -m unittest discover -s tests -v
```

Create a category report from a JSON transaction file:

```powershell
python report_cli.py sample_transactions.json
```

The command prints one `category: amount` line per category.
