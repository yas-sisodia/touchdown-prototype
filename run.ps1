# Start the Touchdown prototype on http://localhost:8040
# First run: installs the Python packages. Delete the data folder to reset the demo data.
Set-Location $PSScriptRoot
python -m pip install -q -r requirements.txt
Start-Process "http://localhost:8040"
python -m uvicorn app.main:app --port 8040 --reload --reload-dir app
