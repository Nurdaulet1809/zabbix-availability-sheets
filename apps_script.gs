/**
 * Google Apps Script web app that receives availability results from zabbix_availability.py.
 *
 * Setup:
 *   1. Open the Google Sheet -> Extensions -> Apps Script, paste this file.
 *   2. Project Settings -> Script properties -> add TOKEN = <same value as GSHEET_WEBAPP_TOKEN>.
 *   3. Deploy -> New deployment -> Web app, execute as "Me", access "Anyone".
 *   4. Put the /exec URL into GSHEET_WEBAPP_URL.
 *
 * Every sheet whose first row contains the headers "ЛУ" and "Доступность" is updated:
 * the row with a matching object number gets the new status.
 */
const ID_HEADER = 'ЛУ';
const STATUS_HEADER = 'Доступность';

function doPost(e) {
  try {
    const body = JSON.parse(e.postData.contents);
    const token = PropertiesService.getScriptProperties().getProperty('TOKEN');
    if (!token || body.token !== token) return json_({ error: 'invalid token' });

    const results = body.results || {};
    const seen = {};
    const sheets = [];
    let updated = 0;

    SpreadsheetApp.getActiveSpreadsheet().getSheets().forEach(function (sh) {
      const values = sh.getDataRange().getValues();
      if (!values.length) return;
      const header = values[0].map(String);
      const idCol = header.indexOf(ID_HEADER);
      const stCol = header.indexOf(STATUS_HEADER);
      if (idCol < 0 || stCol < 0) return;
      sheets.push(sh.getName());
      for (let r = 1; r < values.length; r++) {
        const num = String(values[r][idCol]).replace(/\D/g, '');
        if (num && results.hasOwnProperty(num)) {
          sh.getRange(r + 1, stCol + 1).setValue(results[num]);
          seen[num] = true;
          updated++;
        }
      }
    });

    const missing = Object.keys(results).filter(function (n) { return !seen[n]; });
    return json_({ sheets: sheets, updated: updated, missing: missing });
  } catch (err) {
    return json_({ error: String(err) });
  }
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
