#!/usr/bin/env python3
"""
WebExplorer — Descubre sitios web reales por TLD/región
Fuentes: crt.sh (Certificate Transparency Logs) + Wayback Machine CDX API
"""

import socket
socket.setdefaulttimeout(5)

import argparse
import os
import sqlite3
import time
import re
import random
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import requests
import dns.resolver
import urllib3
from bs4 import BeautifulSoup
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich import box

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
console = Console()

REGIONS = {
    "africa":     [".za", ".ng", ".ke", ".gh", ".tz", ".ug", ".et", ".sn", ".cm", ".ci", ".ma", ".dz", ".tn", ".eg"],
    "oceania":    [".au", ".nz", ".fj", ".pg", ".sb", ".vu", ".ws", ".to"],
    "asia":       [".jp", ".kr", ".th", ".vn", ".id", ".ph", ".my", ".sg", ".bd", ".lk", ".np", ".mm"],
    "latam":      [".mx", ".br", ".ar", ".co", ".cl", ".pe", ".ve", ".ec", ".bo", ".py", ".uy", ".gt", ".hn", ".sv", ".ni", ".cr", ".pa", ".do", ".cu"],
    "europe":     [".de", ".fr", ".es", ".it", ".pt", ".nl", ".be", ".pl", ".ro", ".cz", ".sk", ".hu", ".hr", ".rs", ".bg", ".ua", ".gr"],
    "middleeast": [".sa", ".ae", ".ir", ".iq", ".sy", ".jo", ".lb", ".il", ".tr", ".pk"],
    "generic":    [".com", ".net", ".org", ".io", ".co", ".app", ".dev", ".ai"],
    "new-gtld":   [".xyz", ".online", ".site", ".tech", ".store", ".shop", ".cloud", ".digital", ".world", ".space", ".life", ".live", ".media", ".news"],
    "usa":        [".us", ".gov", ".edu", ".mil"],
    "canada":     [".ca"],
    "uk":         [".uk", ".co.uk", ".org.uk", ".me.uk"],
}

BANNER = """[bold cyan]
 ██╗    ██╗███████╗██████╗ ███████╗██╗  ██╗██████╗ ██╗      ██████╗ ██████╗ ███████╗██████╗
 ██║    ██║██╔════╝██╔══██╗██╔════╝╚██╗██╔╝██╔══██╗██║     ██╔═══██╗██╔══██╗██╔════╝██╔══██╗
 ██║ █╗ ██║█████╗  ██████╔╝█████╗   ╚███╔╝ ██████╔╝██║     ██║   ██║██████╔╝█████╗  ██████╔╝
 ██║███╗██║██╔══╝  ██╔══██╗██╔══╝   ██╔██╗ ██╔═══╝ ██║     ██║   ██║██╔══██╗██╔══╝  ██╔══██╗
 ╚███╔███╔╝███████╗██████╔╝███████╗██╔╝ ██╗██║     ███████╗╚██████╔╝██║  ██║███████╗██║  ██║
  ╚══╝╚══╝ ╚══════╝╚═════╝ ╚══════╝╚═╝  ╚═╝╚═╝     ╚══════╝ ╚═════╝ ╚═╝  ╚═╝╚══════╝╚═╝  ╚═╝
[/bold cyan][dim]  Explorador de internet por TLD — fuente: crt.sh + Wayback Machine[/dim]
"""

_local = threading.local()

def _get_resolver() -> dns.resolver.Resolver:
    if not hasattr(_local, "resolver"):
        r = dns.resolver.Resolver()
        r.lifetime = 3
        r.timeout = 3
        _local.resolver = r
    return _local.resolver


# ── Helpers de descubrimiento ───────────────────────────────────────────────

def _parse_crtsh_json(data: list, tld: str) -> list[str]:
    """Extrae dominios crudos de la respuesta JSON de crt.sh (sin dedup)."""
    domains = []
    for entry in data:
        for d in entry.get("name_value", "").split("\n"):
            d = d.strip().lstrip("*.")
            if d and d.endswith(f".{tld}") and re.match(r'^[a-zA-Z0-9\-\.]+$', d):
                domains.append(d)
    return domains


_CRTSH_RETRIES  = 4   # intentos máximos
_CRTSH_WAIT     = 30  # segundos entre intentos cuando el backend está ocupado
_CRTSH_TIMEOUT  = 60  # segundos esperando respuesta por intento

def _crtsh_global(tld: str, limit: int, log: list | None = None) -> tuple[list[str], str]:
    """Query global a crt.sh con reintentos pacientes. Devuelve (dominios_dedup, msg_error)."""
    headers = {"User-Agent": "WebExplorer/1.0 (educational)"}
    last_error = ""
    for attempt in range(_CRTSH_RETRIES):
        try:
            if attempt > 0 and log is not None:
                log.append(
                    f"[dim yellow]  crt.sh ocupado — esperando {_CRTSH_WAIT}s "
                    f"(intento {attempt + 1}/{_CRTSH_RETRIES})...[/dim yellow]"
                )
                time.sleep(_CRTSH_WAIT)

            resp = requests.get(
                f"https://crt.sh/?q=%.{tld}&output=json",
                timeout=_CRTSH_TIMEOUT,
                headers=headers,
            )
            if resp.status_code in (502, 503, 504):
                last_error = f"HTTP {resp.status_code}"
                continue
            if "text/html" in resp.headers.get("Content-Type", ""):
                last_error = f"HTTP {resp.status_code} (backend caído)"
                continue
            if resp.status_code == 404:
                return [], ""
            if resp.status_code != 200:
                return [], f"HTTP {resp.status_code}"
            raw = _parse_crtsh_json(resp.json(), tld)
            seen: set[str] = set()
            deduped = []
            for d in raw:
                if d not in seen:
                    seen.add(d)
                    deduped.append(d)
                    if len(deduped) >= limit:
                        break
            return deduped, ""
        except requests.exceptions.Timeout:
            last_error = f"timeout ({_CRTSH_TIMEOUT}s)"
        except ValueError:
            return [], "respuesta no-JSON"
        except Exception as e:
            return [], str(e)[:50]
    return [], last_error


def _wayback_raw(tld: str, limit: int, log: list) -> list[str]:
    """Wayback Machine CDX API — devuelve dominios dedup."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; research-tool/1.0)"}
    seen: set[str] = set()
    domains: list[str] = []

    try:
        resp = requests.get(
            "https://web.archive.org/cdx/search/cdx",
            params={
                "url": f"*.{tld}",
                "matchType": "domain",
                "output": "json",
                "fl": "original",
                "collapse": "urlkey",
                "limit": limit * 2,
            },
            timeout=90,
            headers=headers,
        )
        if resp.status_code == 429:
            log.append("[dim red]  wayback: rate limit (omitiendo)[/dim red]")
            return domains
        if resp.status_code != 200:
            log.append(f"[dim red]  wayback: HTTP {resp.status_code}[/dim red]")
            return domains
        data = resp.json()
        for row in data[1:]:
            url = row[0] if row else ""
            m = re.match(r'https?://([^/:?#]+)', url)
            if m:
                domain = m.group(1).lstrip("*.")
                if domain.endswith(f".{tld}") and domain not in seen:
                    if re.match(r'^[a-zA-Z0-9\-\.]+$', domain):
                        seen.add(domain)
                        domains.append(domain)
                        if len(domains) >= limit:
                            break
    except requests.exceptions.Timeout:
        log.append("[dim red]  wayback: timeout[/dim red]")
    except Exception as e:
        log.append(f"[dim red]  wayback: {str(e)[:50]}[/dim red]")

    return domains


def _crtsh_prefixes_parallel(tld: str, limit: int, existing_seen: set[str]) -> list[str]:
    """Prefijos en lotes de 5 en paralelo. Sale si 2 lotes seguidos dan vacío."""
    headers = {"User-Agent": "WebExplorer/1.0 (educational)"}
    lock = threading.Lock()
    seen = set(existing_seen)
    domains: list[str] = []

    def query_prefix(prefix: str) -> tuple[list[str], bool]:
        """Devuelve (dominios, hubo_error_servidor)."""
        for attempt in range(2):
            try:
                resp = requests.get(
                    f"https://crt.sh/?q={prefix}%.{tld}&output=json",
                    timeout=12,
                    headers=headers,
                )
                if resp.status_code in (502, 503, 504):
                    time.sleep(3)
                    continue
                if resp.status_code in (200, 404):
                    if resp.status_code == 404:
                        return [], False
                    return _parse_crtsh_json(resp.json(), tld), False
                return [], False
            except requests.exceptions.Timeout:
                return [], False
            except Exception:
                return [], True
        return [], True  # servidor no responde

    prefixes = list("abcdefghijklmnopqrstuvwxyz")
    random.shuffle(prefixes)
    empty_batches = 0

    for i in range(0, len(prefixes), 5):
        if len(domains) >= limit or empty_batches >= 2:
            break
        batch = prefixes[i:i + 5]
        batch_added = 0
        batch_errors = 0
        with ThreadPoolExecutor(max_workers=5) as ex:
            for fut in as_completed([ex.submit(query_prefix, p) for p in batch]):
                found, had_error = fut.result()
                if had_error:
                    batch_errors += 1
                for d in found:
                    with lock:
                        if d not in seen and len(domains) < limit:
                            seen.add(d)
                            domains.append(d)
                            batch_added += 1
        if batch_added > 0:
            empty_batches = 0
        elif batch_errors == len(batch):
            # lote entero con errores de servidor → crt.sh caído
            empty_batches += 1
        elif batch_errors == 0:
            # lote entero sin datos y sin errores → TLD vacío en crt.sh
            empty_batches += 1
        time.sleep(0.3)

    return domains


URLSCAN_API_KEY = ""  # opcional: pon tu key aquí para evitar 403

# ── Caché SQLite ────────────────────────────────────────────────────────────

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webexplorer")
CACHE_DB  = os.path.join(CACHE_DIR, "cache.db")


def _db_conn() -> sqlite3.Connection:
    os.makedirs(CACHE_DIR, exist_ok=True)
    conn = sqlite3.connect(CACHE_DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS domains (
            tld         TEXT    NOT NULL,
            domain      TEXT    NOT NULL,
            ts          INTEGER NOT NULL,
            ip          TEXT,
            alive       INTEGER,
            https       INTEGER,
            status      INTEGER,
            title       TEXT,
            server      TEXT,
            verified_at INTEGER,
            PRIMARY KEY (tld, domain)
        )
    """)
    # migración para bases existentes sin las columnas nuevas
    for col, typedef in [("ip","TEXT"),("alive","INTEGER"),("https","INTEGER"),
                         ("status","INTEGER"),("title","TEXT"),("server","TEXT"),
                         ("verified_at","INTEGER")]:
        try:
            conn.execute(f"ALTER TABLE domains ADD COLUMN {col} {typedef}")
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return conn


def _cache_save(tld: str, domains: list[str]):
    if not domains:
        return
    try:
        conn = _db_conn()
        ts = int(time.time())
        conn.executemany(
            "INSERT OR IGNORE INTO domains (tld, domain, ts) VALUES (?, ?, ?)",
            [(tld, d, ts) for d in domains],
        )
        conn.commit()
        conn.close()
    except Exception as e:
        console.print(f"[red]  ⚠ cache error: {e}[/red]")


def _cache_save_results(results: list[dict]):
    """Guarda IP, estado HTTP y título de cada dominio verificado."""
    if not results:
        return
    try:
        conn = _db_conn()
        ts = int(time.time())
        conn.executemany("""
            UPDATE domains SET
                ip=?, alive=?, https=?, status=?, title=?, server=?, verified_at=?
            WHERE domain=?
        """, [
            (
                r.get("ip"), 1 if r.get("alive") else 0,
                1 if r.get("https") else 0, r.get("status"),
                (r.get("title") or "")[:200], (r.get("server") or "")[:50],
                ts, r["domain"],
            )
            for r in results
        ])
        conn.commit()
        conn.close()
    except Exception as e:
        console.print(f"[red]  ⚠ cache_results error: {e}[/red]")


def _cache_get(tld: str, limit: int) -> tuple[list[str], float]:
    """Devuelve (dominios, age_days) SOLO para el TLD exacto solicitado."""
    try:
        conn = _db_conn()
        cur = conn.execute(
            "SELECT domain, ts FROM domains WHERE tld = ? ORDER BY ts DESC LIMIT ?",
            (tld, limit),
        )
        rows = cur.fetchall()
        conn.close()
        if not rows:
            return [], 0.0
        newest_ts = max(r[1] for r in rows)
        age_days  = (time.time() - newest_ts) / 86400
        return [r[0] for r in rows], age_days
    except Exception:
        return [], 0.0


def _cache_info():
    """Muestra tabla resumen del contenido de la caché."""
    try:
        conn = _db_conn()
        rows = conn.execute("""
            SELECT tld, COUNT(*) AS total, MAX(ts) AS last_ts
            FROM domains GROUP BY tld ORDER BY last_ts DESC
        """).fetchall()
        conn.close()
    except Exception as e:
        console.print(f"[red]Error leyendo caché: {e}[/red]")
        return

    if not rows:
        console.print("[yellow]La caché está vacía — corre un escaneo primero.[/yellow]")
        return

    table = Table(
        title=f"Caché WebExplorer",
        box=box.ROUNDED, border_style="cyan", header_style="bold cyan",
    )
    table.add_column("TLD",             style="bold white", width=12)
    table.add_column("Dominios",        justify="right",    width=12)
    table.add_column("Último escaneo",  width=20)
    table.add_column("Antigüedad",      width=14)

    now = time.time()
    total_all = 0
    for tld, count, last_ts in rows:
        age = now - last_ts
        if age < 3600:
            age_str = f"{age/60:.0f} min"
        elif age < 86400:
            age_str = f"{age/3600:.1f} horas"
        else:
            age_str = f"{age/86400:.1f} días"
        last_str = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d %H:%M")
        total_all += count
        table.add_row(f".{tld}", str(count), last_str, age_str)

    console.print(table)
    console.print(Panel(
        f"[bold]Total:[/bold] {total_all} dominios  |  "
        f"[bold]TLDs:[/bold] {len(rows)}  |  "
        f"[dim]{CACHE_DB}[/dim]",
        border_style="cyan",
    ))

def _urlscan_raw(tld: str, limit: int, log: list) -> list[str]:
    """urlscan.io search API — devuelve dominios dedup."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; research-tool/1.0)"}
    if URLSCAN_API_KEY:
        headers["API-Key"] = URLSCAN_API_KEY
    seen: set[str] = set()
    domains: list[str] = []
    try:
        resp = requests.get(
            "https://urlscan.io/api/v1/search/",
            params={"q": f"domain:*.{tld}", "size": min(limit * 3, 100)},
            timeout=20,
            headers=headers,
        )
        if resp.status_code in (401, 403):
            # sin API key urlscan bloquea este tipo de query — se omite silenciosamente
            return domains
        if resp.status_code == 429:
            log.append("[dim red]  urlscan: rate limit (omitiendo)[/dim red]")
            return domains
        if resp.status_code != 200:
            log.append(f"[dim red]  urlscan: HTTP {resp.status_code}[/dim red]")
            return domains
        data = resp.json()
        for hit in data.get("results", []):
            domain = hit.get("page", {}).get("domain", "").lstrip("*.")
            if domain.endswith(f".{tld}") and re.match(r'^[a-zA-Z0-9\-\.]+$', domain):
                if domain not in seen:
                    seen.add(domain)
                    domains.append(domain)
                    if len(domains) >= limit:
                        break
    except requests.exceptions.Timeout:
        log.append("[dim red]  urlscan: timeout[/dim red]")
    except Exception as e:
        log.append(f"[dim red]  urlscan: {str(e)[:50]}[/dim red]")
    return domains


def discover_domains(tld: str, limit: int, log: list, use_cache: bool = True) -> list[str]:
    """
    Fase A: crt.sh global + Wayback + urlscan en paralelo.
    Fase B: prefijos en paralelo si aún faltan dominios.
    Caché: guarda tras escaneo exitoso; usa caché si todo falla (mismo TLD únicamente).
    """
    tld_clean = tld.lstrip(".")
    seen: set[str] = set()
    domains: list[str] = []

    def merge(new_list: list[str]) -> int:
        added = 0
        for d in new_list:
            if d not in seen:
                seen.add(d)
                domains.append(d)
                added += 1
        return added

    # ── Fase A: crt.sh + Wayback + urlscan en paralelo ─────────────────────
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_crt = ex.submit(_crtsh_global, tld_clean, limit, log)
        f_wb  = ex.submit(_wayback_raw,  tld_clean, limit, log)
        f_us  = ex.submit(_urlscan_raw,  tld_clean, limit, log)
        crt_domains, crt_error = f_crt.result()
        wb_domains  = f_wb.result()
        us_domains  = f_us.result()

    n_crt = merge(crt_domains)
    n_wb  = merge(wb_domains)
    n_us  = merge(us_domains)

    parts = []
    if n_crt: parts.append(f"crt.sh:{n_crt}")
    if n_wb:  parts.append(f"wayback:{n_wb}")
    if n_us:  parts.append(f"urlscan:{n_us}")
    if parts:
        log.append(f"[dim]  .{tld_clean}: {' + '.join(parts)}[/dim]")
    if crt_error and not n_crt:
        log.append(f"[yellow]  ⚠ crt.sh no disponible ({crt_error})[/yellow]")

    if len(domains) >= limit:
        _cache_save(tld_clean, domains[:limit])
        return domains[:limit]

    # ── Fase B: prefijos en paralelo si aún faltan dominios ────────────────
    still_need = limit - len(domains)
    log.append(f"[dim yellow]  .{tld_clean}: {len(domains)} encontrados, buscando más con prefijos...[/dim yellow]")
    prefix_domains = _crtsh_prefixes_parallel(tld_clean, still_need, seen)
    n_prefix = merge(prefix_domains)
    if n_prefix:
        log.append(f"[dim]  .{tld_clean}: +{n_prefix} via prefijos[/dim]")

    if domains:
        _cache_save(tld_clean, domains)
        return domains[:limit]

    # ── Todas las fuentes fallaron — intentar caché (solo mismo TLD) ────────
    if use_cache:
        cached, age_days = _cache_get(tld_clean, limit)
        if cached:
            age_str = f"{age_days * 24:.0f} horas" if age_days < 1 else f"{age_days:.0f} días"
            log.append(
                f"[yellow]  .{tld_clean}: fuentes caídas → usando caché "
                f"({age_str} de antigüedad, {len(cached)} dominios)[/yellow]"
            )
            return cached
        log.append(f"[red]  .{tld_clean}: sin datos de red y sin caché para este TLD[/red]")

    return []


# ── Verificación DNS + HTTP ─────────────────────────────────────────────────

def check_dns(domain: str) -> str | None:
    try:
        answers = _get_resolver().resolve(domain, "A")
        return str(answers[0])
    except Exception:
        return None


def fetch_site_info(domain: str) -> dict:
    result = {
        "domain": domain, "ip": None, "alive": False,
        "https": False, "title": "", "status": None,
        "server": "", "error": "",
    }

    ip = check_dns(domain)
    if not ip:
        result["error"] = "DNS fail"
        return result
    result["ip"] = ip

    headers = {"User-Agent": "Mozilla/5.0 (compatible; WebExplorer/1.0)"}

    for scheme in ["https", "http"]:
        try:
            with requests.get(
                f"{scheme}://{domain}",
                timeout=(4, 4),
                headers=headers,
                allow_redirects=True,
                verify=False,
                stream=True,
            ) as resp:
                content = b""
                for chunk in resp.iter_content(chunk_size=4096):
                    content += chunk
                    if len(content) > 50_000:
                        break

            result["alive"] = True
            result["https"] = scheme == "https"
            result["status"] = resp.status_code
            result["server"] = resp.headers.get("Server", "")[:30]

            soup = BeautifulSoup(content, "html.parser")
            tag = soup.find("title")
            result["title"] = (tag.get_text(strip=True)[:80] if tag else "[sin título]")
            break

        except requests.exceptions.SSLError:
            continue  # intenta http
        except requests.exceptions.Timeout:
            if scheme == "https":
                continue  # intenta http antes de rendirse
            result["error"] = "Timeout"
            break
        except requests.exceptions.ConnectionError:
            if scheme == "https":
                continue  # puerto 443 cerrado → intenta http
            result["error"] = "Sin conexión"
            break
        except Exception as e:
            result["error"] = str(e)[:40]
            break

    return result


# ── UI ──────────────────────────────────────────────────────────────────────

def print_regions():
    table = Table(title="Regiones disponibles", box=box.ROUNDED, border_style="cyan")
    table.add_column("Región", style="bold yellow")
    table.add_column("TLDs", style="dim")
    for region, tlds in REGIONS.items():
        table.add_row(region, "  ".join(tlds))
    console.print(table)


def run_explorer(tlds: list[str], limit: int, workers: int, output: str | None, use_cache: bool = True):
    console.print(BANNER)

    # ── FASE 1: descubrir dominios ──────────────────────────────────────────
    console.print("\n[bold yellow][ FASE 1 ][/bold yellow] Descubriendo dominios (crt.sh + Wayback en paralelo)...\n")

    all_domains: list[str] = []
    deferred_logs: list[str] = []

    with Progress(
        SpinnerColumn(style="cyan"),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=40, style="cyan", complete_style="bold cyan"),
        TaskProgressColumn(),
        console=console,
        transient=False,
    ) as prog:
        task = prog.add_task("Iniciando...", total=len(tlds))
        for tld in tlds:
            clean = tld.lstrip(".")
            prog.update(task, description=f"[cyan]→ .{clean}[/cyan]")
            found = discover_domains(tld, limit, deferred_logs, use_cache)
            all_domains.extend(found)
            prog.advance(task)

    for msg in deferred_logs:
        console.print(msg)

    if not all_domains:
        console.print("\n[red]No se encontraron dominios.[/red]")
        console.print("[dim]Posibles causas:[/dim]")
        console.print("[dim]  • crt.sh tiene un outage temporal — espera unos minutos y vuelve a intentarlo[/dim]")
        console.print("[dim]  • El TLD tiene muy pocos certificados registrados (ej: .cu)[/dim]")
        console.print("[dim]  • Verifica tu conexión: [/dim][cyan]curl -s https://crt.sh/ | head -1[/cyan]")
        return

    console.print(f"\n[bold green]✓[/bold green] {len(all_domains)} dominios encontrados\n")

    # ── FASE 2: verificar DNS + HTTP ────────────────────────────────────────
    console.print(f"[bold yellow][ FASE 2 ][/bold yellow] Verificando ({workers} hilos, timeout 5s por dominio)...\n")

    results: list[dict] = []
    alive_count = 0

    with Progress(
        SpinnerColumn(style="green"),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=40, style="green", complete_style="bold green"),
        TaskProgressColumn(),
        console=console,
        transient=False,
    ) as prog:
        task = prog.add_task("Escaneando...", total=len(all_domains))

        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_to_domain = {executor.submit(fetch_site_info, d): d for d in all_domains}

            for future in as_completed(future_to_domain):
                try:
                    result = future.result(timeout=12)
                except Exception:
                    result = {
                        "domain": future_to_domain[future], "ip": None, "alive": False,
                        "https": False, "title": "", "status": None,
                        "server": "", "error": "timeout duro",
                    }
                results.append(result)
                if result["alive"]:
                    alive_count += 1
                prog.update(
                    task,
                    description=f"[green]Vivos: {alive_count}[/green]  Escaneados: {len(results)}/{len(all_domains)}",
                )
                prog.advance(task)

    _cache_save_results(results)

    # ── FASE 3: mostrar resultados ──────────────────────────────────────────
    console.print(f"\n[bold yellow][ FASE 3 ][/bold yellow] Resultados\n")

    results.sort(key=lambda x: (not x["alive"], x["domain"]))

    table = Table(
        title=f"Sitios descubiertos — {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        box=box.ROUNDED, border_style="cyan", show_lines=True, header_style="bold cyan",
    )
    table.add_column("",        width=3,  justify="center")
    table.add_column("Dominio", style="bold white", min_width=28)
    table.add_column("IP",      style="dim", width=16)
    table.add_column("TLS",     width=5,  justify="center")
    table.add_column("HTTP",    width=5,  justify="center")
    table.add_column("Título / Error", min_width=35)
    table.add_column("Servidor", style="dim", width=18)

    for r in results:
        if r["alive"]:
            estado     = "[bold green]●[/bold green]"
            tls_icon   = "[green]✓[/green]" if r["https"] else "[red]✗[/red]"
            status_str = f"[green]{r['status']}[/green]" if r["status"] == 200 else f"[yellow]{r['status']}[/yellow]"
            title_str  = f"[white]{r['title']}[/white]"
        else:
            estado     = "[bold red]●[/bold red]"
            tls_icon   = "[dim]—[/dim]"
            status_str = "[dim]—[/dim]"
            title_str  = f"[dim red]{r['error']}[/dim red]"

        table.add_row(
            estado, r["domain"], r["ip"] or "—",
            tls_icon, status_str, title_str, r["server"] or "—",
        )

    console.print(table)

    total  = len(results)
    dns_ok = sum(1 for r in results if r["ip"])
    console.print(Panel(
        f"[bold]Total:[/bold] {total}   "
        f"[bold green]Vivos:[/bold green] {alive_count}   "
        f"[bold yellow]DNS OK:[/bold yellow] {dns_ok}   "
        f"[bold red]Sin respuesta:[/bold red] {total - alive_count}",
        title="[bold cyan]Resumen[/bold cyan]", border_style="cyan",
    ))

    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(f"WebExplorer — {datetime.now().isoformat()}\n")
            f.write(f"TLDs: {', '.join(tlds)}\n\n")
            for r in results:
                if r["alive"]:
                    f.write(f"{r['domain']} | {r['ip']} | {r['status']} | {r['title']}\n")
        console.print(f"\n[green]✓ Guardado en:[/green] {output}")


def main():
    parser = argparse.ArgumentParser(
        description="WebExplorer — Descubre sitios web reales por TLD o región",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Ejemplos:
  python3 webexplorer.py -t .ke              → Kenia
  python3 webexplorer.py -t .ke .ng .za      → varios TLDs
  python3 webexplorer.py -r oceania          → región completa
  python3 webexplorer.py -r generic          → .com .net .org .io ...
  python3 webexplorer.py -r new-gtld         → TLDs modernos (.xyz .tech .store ...)
  python3 webexplorer.py -t .com -l 50       → solo .com, 50 dominios
  python3 webexplorer.py -t .au -l 30 -o resultados.txt
  python3 webexplorer.py --list-regions
        """,
    )
    parser.add_argument("-t", "--tld",       nargs="+", help="TLDs (ej: .au .ke)")
    parser.add_argument("-r", "--region",    help="Región predefinida")
    parser.add_argument("-l", "--limit",     type=int, default=30, help="Dominios por TLD (default: 30)")
    parser.add_argument("-w", "--workers",   type=int, default=15, help="Hilos paralelos (default: 15)")
    parser.add_argument("-o", "--output",    help="Guardar resultados en archivo")
    parser.add_argument("--list-regions",    action="store_true", help="Ver regiones disponibles")
    parser.add_argument("--no-cache",        action="store_true", help="No usar caché como respaldo (igual guarda)")
    parser.add_argument("--cache-info",      action="store_true", help="Ver contenido de la caché local")

    args = parser.parse_args()

    if args.cache_info:
        _cache_info()
        return

    if args.list_regions:
        print_regions()
        return

    if not args.tld and not args.region:
        parser.print_help()
        return

    tlds = []
    if args.region:
        region = args.region.lower()
        if region not in REGIONS:
            console.print(f"[red]Región '{region}' no existe. Usa --list-regions.[/red]")
            return
        tlds = list(REGIONS[region])
    if args.tld:
        tlds += [t if t.startswith(".") else f".{t}" for t in args.tld]

    run_explorer(tlds, args.limit, args.workers, args.output, use_cache=not args.no_cache)


if __name__ == "__main__":
    main()
