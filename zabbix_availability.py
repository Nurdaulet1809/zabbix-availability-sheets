# -*- coding: utf-8 -*-
"""
Check object availability in Zabbix and write the result to a Google Sheet.

Logic:
  object 322 -> find hosts whose name starts with "LU.322." (LU.322.FIX1, LU.322.PTZ1 ...).
  If at least one host has only low-severity problems (or none) -> "available".
  If every host has a problem at or above BAD_MIN_SEVERITY -> "unavailable".

Usage:
  python zabbix_availability.py            -> Zabbix + result file + Google Sheet
  python zabbix_availability.py --zabbix   -> Zabbix + result file only
  python zabbix_availability.py --sheet    -> push an existing result file to the Google Sheet
"""
import re
import sys
import argparse

import requests
import urllib3

# ---- Secrets (passwords, tokens, keys) are not stored in the code.
#      They are read from environment variables or from a .env file next to the script.
def _secret(name, default=""):
    import os as _o, sys as _s
    if _o.environ.get(name):
        return _o.environ[name]
    d = _o.path.dirname(_o.path.abspath(__file__))
    for _ in range(4):                          # .env is searched next to the script and in parent folders
        p = _o.path.join(d, ".env")
        if _o.path.isfile(p):
            with open(p, encoding="utf-8-sig") as f:
                for line in f:
                    k, sep, v = line.strip().partition("=")
                    if sep and not k.startswith("#") and k.strip() == name:
                        return v.strip()
            break
        d = _o.path.dirname(d)
    if _s.stderr:
        print(f"[.env] key not found: {name}", file=_s.stderr)
    return default



# ======================= НАСТРОЙКИ =======================
ZABBIX_URL = _secret("ZABBIX_URL")   # e.g. https://zabbix.example.com/api_jsonrpc.php
ZABBIX_USER = _secret("ZABBIX_USER")
ZABBIX_PASSWORD = _secret("ZABBIX_PASSWORD")
ZABBIX_TOKEN = ""          # если есть API-токен — логин/пароль можно не заполнять
VERIFY_SSL = False         # False, если у Zabbix самоподписанный сертификат

LU_LIST_FILE = "lu_list.txt"      # список номеров ЛУ, по одному в строке
RESULT_FILE = "availability.txt"     # результат: "ЛУ 15<TAB>в доступе"

# Важность проблем в Zabbix:
# 0 = Не классифицировано (серый), 1 = Информация (голубой), 2 = Предупреждение (жёлтый),
# 3 = Средняя (оранжевый), 4 = Высокая (красно-оранжевый), 5 = Чрезвычайная (красный)
# Узел "плохой", если у него есть проблема с важностью >= BAD_MIN_SEVERITY.
BAD_MIN_SEVERITY = 1

# Google Таблица — через Apps Script (веб-приложение) от твоего аккаунта
WEBAPP_URL = _secret("GSHEET_WEBAPP_URL")   # https://script.google.com/macros/s/.../exec
WEBAPP_TOKEN = _secret("GSHEET_WEBAPP_TOKEN")   # тот же, что TOKEN в Apps Script

STATUS_OK = "в доступе"
STATUS_BAD = "не в доступе"
STATUS_NOT_FOUND = "не найден в Zabbix"
# =========================================================


class Zabbix:
    def __init__(self, url, user="", password="", token="", verify=True):
        self.url = url
        self.verify = verify
        self.s = requests.Session()
        self.req_id = 0
        self.auth = None
        if not verify:
            urllib3.disable_warnings()
        ver = self._detect_url()
        self.version = tuple(int(x) for x in ver.split(".")[:2])
        self.header_auth = self.version >= (6, 4)
        if token:
            self.auth = token
        else:
            key = "username" if self.version >= (5, 4) else "user"
            self.auth = self.call("user.login", {key: user, "password": password}, auth=False)
        print(f"Zabbix {ver}: подключено")

    def _detect_url(self):
        """Пробует указанный адрес и типовые варианты пути к API."""
        u = self.url.strip()
        base = re.match(r"(https?://[^/]+)", u)
        base = base.group(1) if base else u
        candidates = [u]
        for path in ("/api_jsonrpc.php", "/zabbix/api_jsonrpc.php"):
            if base + path not in candidates:
                candidates.append(base + path)
        last = ""
        for c in candidates:
            self.url = c
            try:
                ver = self.call("apiinfo.version", {}, auth=False)
                if c != u:
                    print(f"API найден по адресу: {c}  (впиши его в ZABBIX_URL)")
                return ver
            except Exception as e:
                last = str(e)
                print(f"Не подошло: {c}\n   -> {last[:300]}")
        raise SystemExit("\nZabbix API не отвечает ни по одному адресу. Проверь ZABBIX_URL.")

    def call(self, method, params, auth=True):
        self.req_id += 1
        body = {"jsonrpc": "2.0", "method": method, "params": params, "id": self.req_id}
        headers = {"Content-Type": "application/json-rpc"}
        if auth:
            if self.header_auth:
                headers["Authorization"] = "Bearer " + self.auth
            else:
                body["auth"] = self.auth
        r = self.s.post(self.url, json=body, headers=headers, verify=self.verify, timeout=60)
        try:
            data = r.json()
        except ValueError:
            text = " ".join(r.text.split())[:200]
            raise RuntimeError(f"сервер ответил не JSON (HTTP {r.status_code}, итоговый адрес {r.url}): {text}")
        if "error" in data:
            e = data["error"]
            raise RuntimeError(f"Zabbix API {method}: {e.get('message')} {e.get('data')}")
        return data["result"]


def read_numbers(path):
    nums = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.search(r"\d+", line)
            if m:
                n = int(m.group())
                if n not in nums:
                    nums.append(n)
    return nums


def find_hosts(zbx, n):
    """Ищет узлы LU.015. / LU.15. (сначала с ведущими нулями до 3 цифр)."""
    patterns = []
    for p in (f"LU.{n:03d}.", f"LU.{n}."):
        if p not in patterns:
            patterns.append(p)
    for p in patterns:
        hosts = zbx.call("host.get", {
            "output": ["hostid", "host", "name"],
            "search": {"host": p, "name": p},
            "searchByAny": True,
            "startSearch": True,
            "monitored_hosts": True,   # только включённые узлы
        })
        if hosts:
            return hosts
    return []


def check_lu(zbx, n):
    """Возвращает (статус, подробности по узлам)."""
    hosts = find_hosts(zbx, n)
    if not hosts:
        return STATUS_NOT_FOUND, []

    ids = [h["hostid"] for h in hosts]
    triggers = zbx.call("trigger.get", {
        "output": ["triggerid", "priority"],
        "hostids": ids,
        "filter": {"value": 1},      # только в состоянии ПРОБЛЕМА
        "monitored": True,
        "selectHosts": ["hostid"],
    })

    counts = {hid: {"grey": 0, "bad": 0} for hid in ids}
    for t in triggers:
        sev = int(t["priority"])
        for h in t["hosts"]:
            if h["hostid"] in counts:
                counts[h["hostid"]]["bad" if sev >= BAD_MIN_SEVERITY else "grey"] += 1

    details = [(h["host"], counts[h["hostid"]]["grey"], counts[h["hostid"]]["bad"]) for h in hosts]
    any_ok = any(bad == 0 for _, _, bad in details)
    return (STATUS_OK if any_ok else STATUS_BAD), details


def run_zabbix(numbers):
    zbx = Zabbix(ZABBIX_URL, ZABBIX_USER, ZABBIX_PASSWORD, ZABBIX_TOKEN, VERIFY_SSL)
    results = {}
    for i, n in enumerate(numbers, 1):
        try:
            status, details = check_lu(zbx, n)
        except Exception as e:
            status, details = f"ошибка: {e}", []
        results[n] = status
        info = ", ".join(f"{h}[серых {g}, цветных {b}]" for h, g, b in details)
        print(f"[{i}/{len(numbers)}] ЛУ {n}: {status}  {info}")
    return results


def save_results(results, path=RESULT_FILE):
    with open(path, "w", encoding="utf-8") as f:
        for n, status in results.items():
            f.write(f"ЛУ {n}\t{status}\n")
    ok = sum(1 for s in results.values() if s == STATUS_OK)
    bad = sum(1 for s in results.values() if s == STATUS_BAD)
    print(f"\nСохранено в {path}: в доступе {ok}, не в доступе {bad}, прочее {len(results) - ok - bad}")


def load_results(path=RESULT_FILE):
    results = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if "\t" not in line:
                continue
            name, status = line.rstrip("\n").split("\t", 1)
            m = re.search(r"\d+", name)
            if m:
                results[int(m.group())] = status
    return results


def update_sheet(results):
    """Отправляет результаты в Apps Script таблицы (работает от твоего Google-аккаунта)."""
    if not WEBAPP_URL:
        raise SystemExit("Заполни WEBAPP_URL (ссылка /exec из Apps Script)")
    payload = {"token": WEBAPP_TOKEN, "results": {str(n): s for n, s in results.items()}}
    r = requests.post(WEBAPP_URL, json=payload, timeout=300)
    try:
        data = r.json()
    except ValueError:
        text = " ".join(r.text.split())[:300]
        raise SystemExit(f"Apps Script ответил не JSON (HTTP {r.status_code}). "
                         f"Проверь доступ «Все» при развёртывании. Ответ: {text}")
    if data.get("error"):
        raise SystemExit("Ошибка Apps Script: " + data["error"])
    print(f"Google Таблица: листы {data.get('sheets')}, обновлено строк {data.get('updated')}")
    if not data.get("sheets"):
        print("Не найден лист с заголовками «ЛУ» и «Доступность» в первой строке")
    missing = data.get("missing") or []
    if missing:
        print("Нет в таблице: " + ", ".join(f"ЛУ {n}" for n in missing))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zabbix", action="store_true", help="только Zabbix + файл")
    ap.add_argument("--sheet", action="store_true", help="только перенос файла в таблицу")
    a = ap.parse_args()
    do_zbx = a.zabbix or not a.sheet
    do_sheet = a.sheet or not a.zabbix

    if do_zbx:
        results = run_zabbix(read_numbers(LU_LIST_FILE))
        save_results(results)
    else:
        results = load_results()

    if do_sheet:
        update_sheet(results)


if __name__ == "__main__":
    sys.exit(main())
