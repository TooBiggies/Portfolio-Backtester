"""La differenza rispetto a un simulatore di rendimenti lordi deve stare scritta.

È la prima domanda di chi conosce gli altri strumenti, e la risposta sbagliata — «niente,
solo meno serie» — è quella che fa chiudere la pagina. Questi test tengono la risposta
dove serve: nel README, per chi arriva dal repository, e nella pagina, per chi la usa.
"""
from __future__ import annotations

from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parent.parent
README = (RADICE / "README.md").read_text(encoding="utf-8")


def test_il_readme_dichiara_che_il_numero_e_netto():
    assert "al netto delle tasse" in README.lower()
    assert "Che cosa aggiunge a un simulatore di rendimenti lordi" in README


def test_il_readme_dichiara_che_cosa_non_fa():
    """Il perimetro vale anche nella sezione che vende lo strumento."""
    assert "Che cosa non aggiunge" in README
    assert "minusvalenze non sono compensate" in README


def test_il_readme_dichiara_l_aliquota_per_strumento():
    assert "12,5%" in README
    assert "26%" in README


def test_la_pagina_dichiara_la_differenza():
    modulo = pytest.importorskip("streamlit.testing.v1", reason="streamlit non installato")
    at = modulo.AppTest.from_file(str(RADICE / "streamlit_app.py"), default_timeout=180)
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]

    pezzi = []
    for attributo in ("markdown", "caption", "info", "warning", "error"):
        elementi = getattr(at, attributo, None)
        if elementi:
            pezzi.extend(str(getattr(e, "value", "")) for e in elementi)
    testo = " ".join(pezzi).lower()

    assert "imposte sono dentro il numero" in testo
    assert "calcolatrice" in testo
    assert "nessuna previsione" in testo


pytestmark = [pytest.mark.ui, pytest.mark.dati]
