"""Contrôle hors ligne des longitudes géocentriques tropicales.

Source : Astrodienst Swetest (https://www.astro.com/swisseph/swetest.htm),
sorties relevées le 5 décembre 2026 avec -eswe -ut12:00:00 -fPlZ.
Série : -b15.7.1990 -n3 -s6574 ; astéroïdes avec -ps -xs<numéro>,
Soleil/Lune avec -p01, Chiron -pD, Cérès -pF. Les deux cas historiques
sont des requêtes à une date (-n1), mêmes options et même heure UT.
Pour une mise à jour officielle, recouper toute divergence dans Swetest
avant de modifier une référence. Ce contrôle porte sur les dates listées.
"""
import math
import os
from pathlib import Path
import unittest

import swisseph as swe


DATES = ((1990, 7, 15), (2008, 7, 14), (2026, 7, 14))
TOLERANCE_ARCSEC = 0.03
# La Lune amplifie les différences de ΔT entre le moteur 2.10.03 et Swetest 3.
MOON_TOLERANCE_ARCSEC = 0.30
EPHE = Path(__file__).resolve().parents[1] / "ephe"

# Les identifiants texte désignent les astéroïdes des packs (AST_OFFSET).
REFERENCE = (
    ('2101', 'Adonis', (177.5029176, 179.0906495, 180.7177442)),
    ('1388', 'Aphrodite', (153.1167194, 348.3257022, 120.5354769)),
    ('433', 'Éros', (56.2111322, 120.0553326, 189.0360129)),
    ('3', 'Junon', (219.6703947, 255.7598663, 306.5531029)),
    ('16', 'Psyché', (57.2935798, 221.9829653, 119.8867742)),
    ('3811', 'Karma', (356.6771356, 124.5008073, 217.8131057)),
    ('638', 'Moira', (41.2615495, 36.7461262, 31.6992184)),
    ('97', 'Klotho', (172.7837071, 205.4334865, 238.4948710)),
    ('120', 'Lachesis', (27.4618811, 101.7291472, 179.4106533)),
    ('273', 'Atropos', (68.9727247, 29.8720634, 312.6916452)),
    ('7066', 'Nessus', (181.1095030, 313.4612203, 352.8873605)),
    ('157', 'Déjanire', (318.0846975, 82.7820743, 205.0744460)),
    ('174', 'Phèdre', (93.4724892, 25.0894667, 220.5737560)),
    ('4386', 'Lust', (137.5706818, 233.5824747, 317.7927444)),
    ('4', 'Vesta', (46.0987918, 34.7144241, 21.9440147)),
    ('2', 'Pallas', (93.6333846, 51.9864245, 20.0898107)),
    ('408', 'Fama', (333.9716883, 58.7248431, 123.6565418)),
    ('1862', 'Apollo', (132.3544282, 139.9714229, 148.4659336)),
    ('6583', 'Destinn', (306.5155453, 12.3356000, 65.9946827)),
    ('10', 'Hygie', (353.8556781, 64.1069707, 120.0839420)),
    ('2878', 'Panacea', (274.0765089, 85.2910718, 180.8572424)),
    ('4581', 'Asclepius', (198.9380430, 57.2395860, 165.7420186)),
    ('1027', 'Aesculapia', (23.0238250, 84.3654918, 155.4880954)),
    ('10199', 'Chariklo', (89.0024714, 215.4703672, 325.6527555)),
    (swe.SUN, 'Soleil', (112.7461554, 112.4118171, 112.0768530)),
    (swe.MOON, 'Lune', (23.2570459, 249.9729264, 113.4075543)),
    (swe.CHIRON, 'Chiron', (109.2279386, 319.9238169, 30.6831951)),
    (swe.CERES, 'Cérès', (130.9948523, 104.2239002, 78.8362931)),
)

HISTORICAL = (
    ("7066", "Nessus", (1920, 10, 15), 9.5100732),
    ("4581", "Asclepius", (1936, 10, 15), 232.3863436),
)


class EphemerisReferenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Le fichier partagé et les fichiers planétaires/lunaires sont indispensables.
        for filename in ("sepl_18.se1", "semo_18.se1", "seas_18.se1"):
            if not (EPHE / filename).is_file():
                raise AssertionError(f"Fichier d'éphémérides absent : ephe/{filename}")
        cls.previous_path = os.environ.pop("SE_EPHE_PATH", None)
        swe.close()
        swe.set_ephe_path(str(EPHE))

    @classmethod
    def tearDownClass(cls):
        swe.close()
        if cls.previous_path is not None:
            os.environ["SE_EPHE_PATH"] = cls.previous_path

    def assert_position(self, body, name, date, expected):
        identifier = swe.AST_OFFSET + int(body) if isinstance(body, str) else body
        tolerance = MOON_TOLERANCE_ARCSEC if body == swe.MOON else TOLERANCE_ARCSEC
        case = f"{name} {date[0]:04d}-{date[1]:02d}-{date[2]:02d} à 12:00 UTC"
        with self.subTest(corps=name, date=date):
            instant = swe.julday(*date, 12.0, swe.GREG_CAL)
            coords, flags = swe.calc_ut(instant, identifier, swe.FLG_SWIEPH | swe.FLG_SPEED)
            self.assertTrue(flags & swe.FLG_SWIEPH, f"{case} : éphémérides officielles non utilisées (flags={flags}).")
            self.assertTrue(math.isfinite(coords[0]), f"{case} : longitude non finie.")
            delta = ((coords[0] - expected + 180.0) % 360.0 - 180.0) * 3600.0
            self.assertLessEqual(
                abs(delta), tolerance,
                f"{case} : calcul {coords[0]:.7f}° ; Swetest {expected:.7f}° ; "
                f"écart {delta:+.4f} secondes d'arc (limite {tolerance:.2f}).",
            )

    def test_positions(self):
        for body, name, longitudes in REFERENCE:
            for date, expected in zip(DATES, longitudes, strict=True):
                self.assert_position(body, name, date, expected)

    def test_known_historical_differences(self):
        for body, name, date, expected in HISTORICAL:
            self.assert_position(body, name, date, expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
