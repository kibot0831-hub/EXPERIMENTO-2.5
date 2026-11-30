"""
learn.py — que ha aprendido el bot de SUS PROPIAS operaciones cerradas (papel o real).

  python learn.py --state state.json            # lecciones con lo acumulado
  python learn.py --state state.json --real     # solo operaciones reales      (--paper: solo papel)

main.py lo ejecuta solo cada LEARN_EVERY_HOURS y manda el resultado por Telegram.

Principio: este modulo NUNCA cambia un parametro por si solo. Con unos cientos de operaciones de tendencia/momentum,
casi cualquier "leccion" que se vea (esta moneda pierde, los SHORT fallan, los lunes van mal...) es casualidad: en tus propios
datos (README) 240 combinaciones dieron mejor t = 1.58 cuando el azar puro daba ~2.76. Un bot que se reajusta tras cada
perdida solo aprende ruido y empeora. Por eso aqui el aprendizaje es:

  1. REGISTRAR  cada operacion con su contexto (pico y peor punto en R, fuerza, riesgo, coste, posiciones abiertas,
                racha de perdidas de la moneda, señal contraria, deslizamiento real de entrada).
  2. MEDIR      una lista FIJA de hipotesis (la de abajo; no crece sola) con el mismo error agrupado por semana que usa
                analiza_csv.py y con correccion de Holm por pruebas multiples.
  3. PROPONER   solo si una hipotesis pasa Holm, mantiene el signo en las dos mitades del tiempo y tiene >= 30 operaciones
                por grupo. Es un HALLAZGO: candidata a adoptar, que luego debe repetirse con operaciones NUEVAS.
  4. ADOPTAR    lo decides tu, con las variables MIN_STRENGTH / COOLDOWN_LOSSES / MAX_SAME_DIR / SIDE_FILTER / MAX_COST_R
                (los filtros solo actuan en REAL; el papel sigue registrando todo para seguir midiendolos).

Lo unico que se puede corregir sin mucho riesgo es lo MEDIBLE sin ruido: los costes reales (deslizamiento de entrada
frente al supuesto en SLIP_PCT). Eso si se señala directamente.
"""
import argparse
import json
import math

import numpy as np
import pandas as pd

import config
from analiza_csv import TF_MS, stats

MS_DAY = 86_400_000
MIN_GROUP = 30

# Hipotesis FIJADAS de antemano. No se añaden mas al ver resultados (cada una extra sube la probabilidad de falsos hallazgos).
HYP = [
    dict(key="dir", col="dir", name="LONG frente a SHORT", mode="bin"),
    dict(key="strength", col="strength", name="señal fuerte (fuerza >= mediana)", mode="median"),
    dict(key="risk_pct", col="risk_pct", name="stop ancho (riesgo % >= mediana)", mode="median"),
    dict(key="cost_r", col="cost_r", name="coste alto en R (>= mediana)", mode="median"),
    dict(key="n_open", col="n_open", name="muchas abiertas al entrar (>= mediana)", mode="median"),
    dict(key="same_dir", col="same_dir", name="3+ abiertas ya en el mismo sentido", mode="thr", thr=3),
    dict(key="sym_losses", col="sym_losses", name="moneda con 2+ pérdidas seguidas", mode="thr", thr=2),
]


def knob(key, a_is_worse, med):
    """Variable que adoptaria la leccion, o None si el bot no tiene filtro para ella."""
    if key == "dir":
        return "SIDE_FILTER=SHORT" if a_is_worse else "SIDE_FILTER=LONG"      # a = LONG
    if key == "strength":
        return None if a_is_worse else f"MIN_STRENGTH={med:.1f}"
    if key == "cost_r":
        return f"MAX_COST_R={med:.2f}" if a_is_worse else None
    if key == "same_dir":
        return "MAX_SAME_DIR=3" if a_is_worse else None
    if key == "sym_losses":
        return "COOLDOWN_LOSSES=2" if a_is_worse else None
    return None


# ------------------------------------------------------------------ datos
def frame(closed):
    rows = []
    for x in closed:
        tg = x.get("tags") or {}
        opp = x.get("opp") or {}
        bt = x.get("t_sig") or int(x["closed"] * 1000 - (x["bars"] + 1) * TF_MS.get(x["tf"], 14400e3))
        rows.append(dict(closed=x["closed"], symbol=x["symbol"], tf=x["tf"], dir=x["dir"], bar_time=int(bt),
                         R_bruto=x["r_gross"], R_neto=x["r_net"], velas=x["bars"], paper=bool(x.get("paper")),
                         mfe_r=x.get("mfe_r"), mae_r=x.get("mae_r"), slip_r=x.get("slip_r"),
                         strength=tg.get("strength"), risk_pct=tg.get("risk_pct"), cost_r=tg.get("cost_r"),
                         n_open=tg.get("n_open"), same_dir=tg.get("same_dir"), sym_losses=tg.get("sym_losses"),
                         opp_r=opp.get("r")))
    df = pd.DataFrame(rows)
    return df.sort_values("closed").reset_index(drop=True) if len(df) else df


def _p(z):
    return math.erfc(abs(z) / math.sqrt(2)) if z == z else 1.0


def _holm(ps, alpha=0.05):
    k, rej = len(ps), [False] * len(ps)
    for rank, i in enumerate(np.argsort(ps)):
        if ps[i] <= alpha / (k - rank):
            rej[i] = True
        else:
            break
    return rej


def _split(df, h):
    """(mascara del grupo A, mediana usada) o (None, None) si la hipotesis no es contrastable con estos datos."""
    v = df[h["col"]]
    ok = v.notna()
    if ok.sum() < 2 * MIN_GROUP:
        return None, None
    if h["mode"] == "bin":
        a = ok & (v == 1)
        return a, None
    if h["mode"] == "thr":
        return ok & (v >= h["thr"]), h["thr"]
    med = float(v[ok].median())
    a = ok & (v >= med)
    if (ok & ~a).sum() == 0:
        a = ok & (v > med)
    return a, med


def test_hypotheses(df):
    """Una fila por hipotesis; la correccion de Holm cuenta TODAS las hipotesis (contrastables o no)."""
    out, ps = [], []
    mid = (df["bar_time"].min() + df["bar_time"].max()) / 2 if len(df) else 0
    for h in HYP:
        a, med = _split(df, h)
        row = dict(h=h, med=med, p=1.0, ok=False)
        if a is not None:
            b = df[h["col"]].notna() & ~a
            A, B = df[a], df[b]
            if len(A) >= MIN_GROUP and len(B) >= MIN_GROUP:
                sa, sb = stats(A), stats(B)
                se = math.sqrt(sa["se"] ** 2 + sb["se"] ** 2)
                diff = sa["avg"] - sb["avg"]
                z = diff / se if se and se > 0 else float("nan")
                signs = []
                for early in (True, False):
                    pa, pb = ((A[A["bar_time"] < mid], B[B["bar_time"] < mid]) if early
                              else (A[A["bar_time"] >= mid], B[B["bar_time"] >= mid]))
                    signs.append(np.sign(pa["R_neto"].mean() - pb["R_neto"].mean()) if len(pa) >= 10 and len(pb) >= 10 else 0)
                row.update(ok=True, sa=sa, sb=sb, diff=diff, z=z, p=_p(z), se=se,
                           consistent=signs[0] != 0 and signs[0] == signs[1] == np.sign(diff))
        out.append(row)
        ps.append(row["p"])
    for row, rej in zip(out, _holm(ps)):
        row["holm"] = rej
    return out


# ------------------------------------------------------------------ informe
def lessons(closed, min_n=30):
    df = frame(closed)
    n = len(df)
    L = []
    if n < min_n:
        L.append(f"Lecciones: hay {n} operaciones cerradas y hacen falta {min_n} para empezar a distinguir algo del azar.")
        if n:
            L.append(f"(Por ahora: R neto medio {df['R_neto'].mean():+.2f}, total {df['R_neto'].sum():+.1f}R. No saques conclusiones.)")
        return L

    # 1) salud
    s = stats(df)
    r = df["R_neto"].to_numpy(float)
    eq = np.cumsum(r)
    dd = float((eq - np.maximum.accumulate(np.r_[0.0, eq])[1:]).min())
    run = best = 0
    for x in r:
        run = run + 1 if x <= 0 else 0
        best = max(best, run)
    last, prev = r[-20:], r[:-20]
    L.append(f"LECCIONES · {n} operaciones ({'real' if not df['paper'].all() else 'papel'}) · R neto medio {s['avg']:+.3f} · "
             f"t {s['t']:+.2f} (error agrupado por semana) · win {s['win']:.0f}% · PF {s['pf']:.2f}")
    L.append(f"Últimas 20: {last.mean():+.2f}R/op" + (f" · anteriores: {prev.mean():+.2f}R/op" if len(prev) else "") +
             f" · peor racha: {best} pérdidas seguidas · peor caída: {dd:.1f}R")
    if s["se"] == s["se"] and s["se"] > 0:
        L.append(f"Potencia: con este error solo se distingue de 0 una ventaja >= {2 * s['se']:.2f}R por operación; "
                 f"{'hoy NO se puede afirmar ventaja ni su ausencia con confianza' if abs(s['t']) < 2 else 'el signo ya es distinguible'}.")

    # 2) anatomia de las salidas
    m = df.dropna(subset=["mfe_r"])
    if len(m) >= min_n:
        gave = ((m["mfe_r"] >= 1) & (m["R_bruto"] < 0)).sum()
        reach = (m["mfe_r"] >= 1).sum()
        w = m[(m["R_bruto"] > 0) & (m["mfe_r"] > 0)]
        cap = float((w["R_bruto"] / w["mfe_r"]).median()) if len(w) else float("nan")
        loser_peak = float(m[m["R_bruto"] <= 0]["mfe_r"].median())
        L.append("")
        L.append(f"Cómo se escapan las ganancias: {reach} de {len(m)} llegaron a +1R y {gave} de ellas acabaron en pérdida; "
                 f"las ganadoras se quedan con el {100 * cap:.0f}% de su pico (mediana); las perdedoras llegaron a +{loser_peak:.1f}R de pico (mediana).")
        L.append("Es descriptivo: es el precio de un trailing de 3 ATR. Cambiar K_TRAIL por esto sería sobreajustar; "
                 "se prueba con screener.py --null, no aquí.")

    # 3) hipotesis fijas con Holm
    res = test_hypotheses(df)
    L.append("")
    L.append(f"Hipótesis fijas (Holm sobre {len(HYP)}; hallazgo = pasa Holm + mismo signo en las dos mitades + >= {MIN_GROUP} por grupo):")
    found = []
    for x in res:
        h = x["h"]
        if not x["ok"]:
            L.append(f"  · {h['name']}: sin datos suficientes todavía")
            continue
        sa, sb = x["sa"], x["sb"]
        if x["holm"] and x["consistent"]:
            tag = "HALLAZGO"
            found.append(x)
        elif x["holm"]:
            tag = "pasa Holm pero cambia de signo entre mitades → no vale"
        elif x["p"] < 0.05:
            tag = "p < 0.05 sin corregir: con 7 pruebas es lo esperable por azar → ruido"
        else:
            tag = "ruido"
        L.append(f"  · {h['name']}: n={sa['n']} R={sa['avg']:+.2f} | resto n={sb['n']} R={sb['avg']:+.2f} · "
                 f"Δ={x['diff']:+.2f} p={x['p']:.2f} → {tag}")
    if found:
        L.append("")
        for x in found:
            h = x["h"]
            a_worse = x["diff"] < 0
            k = knob(h["key"], a_worse, x["med"])
            peor = "el grupo marcado" if a_worse else "el resto"
            L.append(f"CANDIDATA: rinde peor {peor} en «{h['name']}». "
                     + (f"Si decides adoptarla: {k} (solo real). " if k else "El bot no tiene filtro para esto; solo observar. ")
                     + "Antes debe repetirse con operaciones NUEVAS.")
    else:
        L.append("Ninguna hipótesis supera el filtro: el bot NO ha encontrado nada que corregir con seguridad. "
                 "Lo correcto con estos datos es no tocar nada y seguir acumulando.")

    # 4) señal contraria
    o = df.dropna(subset=["opp_r"])
    L.append("")
    if len(o) >= 15:
        d = o.assign(R_neto=o["R_bruto"] - o["opp_r"])
        sd = stats(d)
        veredicto = "Seguir el trailing es mejor" if sd["avg"] > 0 else "Cerrar antes habría sido mejor"
        conclu = " (no concluyente: |t| < 2)" if abs(sd["t"]) < 2 else ""
        L.append(f"Señal contraria (n={len(o)}): cerrar en ese momento habría dado {o['opp_r'].mean():+.2f}R bruto frente a "
                 f"{o['R_bruto'].mean():+.2f}R siguiendo el trailing (diferencia {sd['avg']:+.2f}R, t {sd['t']:+.2f}). {veredicto}{conclu}.")
    else:
        L.append(f"Señal contraria: {len(o)} casos anotados (hacen falta 15 para comparar 'cerrar aquí' con seguir el trailing).")

    # 5) costes reales (solo real)
    rl = df.dropna(subset=["slip_r", "cost_r"])
    rl = rl[~rl["paper"]]
    if len(rl) >= 5:
        assumed = float((rl["cost_r"] * config.SLIP_PCT / (2 * (config.FEE_PCT + config.SLIP_PCT))).mean())
        real = float(rl["slip_r"].mean())
        L.append(f"Costes reales (n={len(rl)}): deslizamiento de entrada {real:+.3f}R de media frente a {assumed:.3f}R supuesto en SLIP_PCT. "
                 + ("→ sube SLIP_PCT: los backtests están siendo optimistas." if real > 2 * assumed and real > 0.02 else "Coherente con el supuesto."))
    return L


def report_text(closed, min_n=30):
    L = lessons(closed, min_n)
    L.append("")
    L.append("Nada se aplica solo. Un hallazgo es una candidata, no una orden.")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default=config.STATE_FILE)
    ap.add_argument("--min-n", type=int, default=config.LEARN_MIN_N)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--real", action="store_true", help="solo operaciones reales")
    g.add_argument("--paper", action="store_true", help="solo operaciones en papel")
    a = ap.parse_args()
    with open(a.state, encoding="utf-8") as f:
        closed = json.load(f).get("closed", [])
    if a.real:
        closed = [x for x in closed if not x.get("paper")]
    if a.paper:
        closed = [x for x in closed if x.get("paper")]
    print(report_text(closed, a.min_n))


if __name__ == "__main__":
    main()
