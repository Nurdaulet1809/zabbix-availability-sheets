# Zabbix availability → Google Sheets

Checks a list of objects in Zabbix and writes "available / unavailable" into a Google Sheet.

Each object in Zabbix is a group of hosts named like `LU.322.FIX1`, `LU.322.PTZ1` and so on.
Every morning someone needed a table of which objects are up. Doing it by hand for hundreds of objects took ages.

## How it decides

For object `322` the script finds all hosts whose name starts with `LU.322.`:

- if at least one host has no problems, or only low-severity ones → **available**
- if every host has a problem at or above `BAD_MIN_SEVERITY` → **unavailable**
- no hosts found → **not found in Zabbix**

Results are saved to a text file and pushed to Google Sheets.

## Google Sheets without a service account

Instead of setting up Google Cloud credentials, the sheet has a tiny Apps Script web app (`apps_script.gs`)
that accepts the results over HTTPS, checks a shared token and updates the right rows.
Any sheet whose first row has the headers `ЛУ` and `Доступность` is updated. The response tells you how many rows were
updated and which objects were missing from the sheet.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
cp lu_list.example.txt lu_list.txt    # one object number per line
```

Then deploy `apps_script.gs` (instructions are at the top of the file) and put its `/exec` URL and token into `.env`.

```bash
python zabbix_availability.py            # Zabbix + file + Google Sheet
python zabbix_availability.py --zabbix   # only check Zabbix and save the file
python zabbix_availability.py --sheet    # only push the saved file to the sheet
```

## Tech

Python 3, `requests`, Zabbix JSON-RPC API, Google Apps Script.

## License

MIT
