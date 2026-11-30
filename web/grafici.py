"""Grafici disegnati dal server in SVG: nessuna libreria JavaScript, pesano pochi KB e funzionano ovunque."""
from decimal import Decimal


def _tondo(v):
    """Arrotonda il massimo dell'asse a un numero "bello" (1, 2, 2.5, 5 × 10^n)."""
    v = float(v)
    if v <= 0:
        return 1.0
    import math
    e = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * e:
            return m * e
    return 10 * e


def _breve(v):
    v = float(v)
    a = abs(v)
    if a >= 1_000_000:
        return f"{v / 1_000_000:.1f}M".replace(".", ",")
    if a >= 1000:
        return f"{v / 1000:.0f}k" if a >= 10000 else f"{v / 1000:.1f}k".replace(".", ",")
    return f"{v:.0f}"


def barre(serie, altezza=200, gruppo=56):
    """serie: lista di dict {etichetta, ricavi, costi, margine, titolo}.
    Restituisce le coordinate per il template web/_grafico.html."""
    if not serie:
        return None
    alto = max([max(float(s["ricavi"]), float(s["costi"]), float(s["margine"])) for s in serie] + [0])
    basso = min([float(s["margine"]) for s in serie] + [0])
    alto = _tondo(alto) if alto > 0 else 1.0
    basso = -_tondo(-basso) if basso < 0 else 0.0
    sx, top, bottom = 52, 10, 26
    h = altezza - top - bottom
    larghezza = sx + gruppo * len(serie) + 8

    def y(v):
        return top + (alto - float(v)) / (alto - basso) * h

    zero = y(0)
    tacche = []
    passi = 4
    for i in range(passi + 1):
        v = basso + (alto - basso) * i / passi
        tacche.append({"y": round(y(v), 1), "testo": _breve(v)})
    b = max(8, min(28, int(gruppo * 0.28)))
    punti, colonne = [], []
    for i, s in enumerate(serie):
        x0 = sx + i * gruppo + (gruppo - 2 * b - 4) / 2
        r, c, m = float(s["ricavi"]), float(s["costi"]), float(s["margine"])
        colonne.append({
            "xr": round(x0, 1), "yr": round(min(y(r), zero), 1), "hr": round(abs(zero - y(r)), 1),
            "xc": round(x0 + b + 4, 1), "yc": round(min(y(c), zero), 1), "hc": round(abs(zero - y(c)), 1),
            "w": b, "xl": round(sx + i * gruppo + gruppo / 2, 1), "etichetta": s["etichetta"],
            "titolo": s.get("titolo", s["etichetta"]), "ricavi": s["ricavi"], "costi": s["costi"], "margine": s["margine"],
        })
        punti.append(f"{round(sx + i * gruppo + gruppo / 2, 1)},{round(y(m), 1)}")
    return {"larghezza": larghezza, "altezza": altezza, "zero": round(zero, 1), "tacche": tacche, "colonne": colonne,
            "punti": " ".join(punti), "punti_lista": [p.split(",") for p in punti], "sx": sx, "etichetta_y": altezza - 8}


def serie_da_totali(righe):
    """righe: [(etichetta, titolo, VoceMargine)]"""
    return [{"etichetta": e, "titolo": t, "ricavi": v.ricavi, "costi": v.costi, "margine": v.margine}
            for e, t, v in righe]
