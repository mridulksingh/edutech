"""
question_classifier.py
Deterministic Pass 3: assign category, subcategory, difficulty_level
using keyword scoring. LLM fallback only when confidence < THRESHOLD.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from src.utils.context_manager import QuestionContext

CONFIDENCE_THRESHOLD = 0.40

_PHYSICS_RULES: List[Tuple[str, str, List[str], float]] = [
    ("Particles and Radiation", "Atomic structure", ["isotope", "nucleon", "proton number", "atomic number", "mass number", "nucleus", "nuclide", "specific charge"], 1.0),
    ("Particles and Radiation", "Stable and unstable nuclei", ["radioactive decay", "alpha decay", "beta decay", "gamma decay", "strong nuclear force", "repulsive", "attractive", "fm", "alpha particle", "beta particle", "emission"], 1.0),
    ("Particles and Radiation", "Particles, antiparticles and photons", ["antiparticle", "positron", "antineutrino", "annihilation", "pair production", "photon energy", "gamma photon", "E = hf"], 1.0),
    ("Particles and Radiation", "Particle interactions", ["exchange particle", "W boson", "virtual photon", "Feynman", "weak interaction", "electromagnetic interaction", "strong interaction", "conservation"], 1.0),
    ("Particles and Radiation", "Classification of particles", ["hadron", "lepton", "meson", "baryon", "lepton number", "baryon number", "strangeness", "pion", "kaon"], 1.0),
    ("Particles and Radiation", "Quarks and antiquarks", ["quark", "antiquark", "up quark", "down quark", "strange quark", "quark character", "uud", "udd", "charm"], 1.0),
    ("Particles and Radiation", "The photoelectric effect", ["photoelectric", "work function", "threshold frequency", "stopping potential", "photoelectron", "eVs", "photon", "hf"], 1.0),
    ("Particles and Radiation", "Energy levels and photon emission", ["energy level", "emission spectrum", "absorption spectrum", "spectral line", "de-excitation", "ground state", "excited state", "ionisation energy", "eV"], 1.0),
    ("Particles and Radiation", "Wave-particle duality", ["de Broglie", "wavelength", "electron diffraction", "wave nature", "particle nature", "diffraction pattern", "lambda = h/p"], 1.0),
    ("Waves", "Progressive and stationary waves", ["stationary wave", "standing wave", "node", "antinode", "first harmonic", "fundamental", "frequency", "wavelength", "transverse", "longitudinal", "amplitude"], 0.8),
    ("Waves", "Refraction, diffraction and interference", ["refraction", "refractive index", "Snell", "critical angle", "total internal reflection", "diffraction grating", "slit", "interference", "fringe", "Young", "double slit", "path difference", "coherent", "monochromatic", "prism"], 1.0),
    ("Mechanics and Materials", "Scalars and vectors", ["scalar", "vector", "resultant", "component", "resolve", "bearing", "north", "velocity", "displacement"], 0.8),
    ("Mechanics and Materials", "Moments", ["moment", "torque", "couple", "hinge", "pivot", "clockwise", "anticlockwise", "principle of moments", "turning effect", "tension in cable", "cable"], 1.0),
    ("Mechanics and Materials", "Motion along a straight line", ["suvat", "acceleration", "velocity", "deceleration", "distance", "displacement", "time", "uniform motion", "v = u + at", "free fall", "terminal velocity"], 0.7),
    ("Mechanics and Materials", "Projectile motion", ["projectile", "horizontal", "vertical component", "parabola", "range", "time of flight"], 1.0),
    ("Mechanics and Materials", "Newton's laws of motion", ["Newton", "resultant force", "net force", "F = ma", "third law", "action reaction", "inertia", "equilibrium"], 1.0),
    ("Mechanics and Materials", "Momentum", ["momentum", "impulse", "conservation of momentum", "collision", "elastic", "inelastic", "change in momentum"], 1.0),
    ("Mechanics and Materials", "Work, energy and power", ["work done", "kinetic energy", "potential energy", "gravitational pe", "power", "efficiency", "joule", "watt"], 0.9),
    ("Mechanics and Materials", "Bulk properties of solids", ["stress", "strain", "Young modulus", "elastic limit", "plastic", "brittle", "ductile", "tensile", "extension", "Hooke", "spring constant", "force-extension"], 1.0),
    ("Electricity", "Basics of electricity", ["current", "charge", "coulomb", "electron flow", "conventional current", "drift velocity", "number density"], 0.8),
    ("Electricity", "Current-voltage characteristics", ["I-V", "ohmic", "diode", "filament lamp", "thermistor", "characteristic", "non-linear"], 1.0),
    ("Electricity", "Resistivity", ["resistivity", "resistance wire", "cross-sectional area", "R = ρL/A", "diameter", "length of wire"], 1.0),
    ("Electricity", "Circuits", ["series circuit", "parallel circuit", "total resistance", "potential divider", "voltmeter", "ammeter", "kirchhoff"], 0.9),
    ("Electricity", "Electromotive force and internal resistance", ["emf", "internal resistance", "terminal pd", "terminal potential", "lost volts", "short circuit current", "ε = I(R+r)"], 1.0),
    ("Further Mechanics and Thermal Physics", "Circular motion", ["circular motion", "angular speed", "angular velocity", "centripetal", "centrifugal", "radian", "rpm", "turntable", "period of rotation", "frequency of rotation"], 1.0),
    ("Further Mechanics and Thermal Physics", "Simple harmonic motion", ["SHM", "simple harmonic", "oscillation", "amplitude", "time period", "pendulum", "spring mass", "x = A cos", "displacement-time", "restoring force", "in phase", "phase"], 1.0),
    ("Further Mechanics and Thermal Physics", "Forced vibrations and resonance", ["resonance", "natural frequency", "forced vibration", "damping", "overdamped", "underdamped", "driving frequency"], 1.0),
    ("Further Mechanics and Thermal Physics", "Ideal gases", ["ideal gas", "Boyle", "Charles", "pressure law", "pV = nRT", "moles", "Avogadro", "gas constant", "kelvin", "absolute temperature"], 1.0),
    ("Nuclear Physics", "Radioactivity", ["half-life", "activity", "decay constant", "count rate", "Geiger", "radioactive", "A = λN", "becquerel"], 1.0),
    ("Nuclear Physics", "Nuclear instability", ["nuclear instability", "N-Z graph", "neutron-proton ratio", "beta plus", "beta minus", "electron capture"], 1.0),
    ("Nuclear Physics", "Nuclear radius", ["nuclear radius", "nuclear density", "fm", "charge radius", "R = R0 A^(1/3)"], 1.0),
    ("Nuclear Physics", "Mass and energy", ["mass defect", "binding energy", "binding energy per nucleon", "fission", "fusion", "E = mc²", "atomic mass unit", "amu", "mass-energy equivalence"], 1.0),
]

_MATHS_RULES: List[Tuple[str, str, List[str], float]] = [
    ("Pure Mathematics", "Algebra and functions", ["factor theorem", "remainder theorem", "polynomial", "rational function", "partial fractions", "modulus function", "composite function", "inverse function"], 1.0),
    ("Pure Mathematics", "Coordinate geometry", ["circle equation", "tangent to circle", "chord", "midpoint", "perpendicular bisector", "locus"], 1.0),
    ("Pure Mathematics", "Differentiation", ["differentiate", "derivative", "gradient function", "chain rule", "product rule", "quotient rule", "stationary point", "d/dx"], 1.0),
    ("Pure Mathematics", "Integration", ["integrate", "integrating", "area under curve", "definite integral", "indefinite integral", "trapezium rule", "∫"], 1.0),
    ("Pure Mathematics", "Trigonometry", ["sin", "cos", "tan", "radian", "identity", "CAST", "arcsin", "trigonometric equation", "sine rule", "cosine rule"], 0.8),
    ("Pure Mathematics", "Sequences and series", ["arithmetic sequence", "geometric sequence", "binomial expansion", "sigma notation", "sum to infinity", "common ratio", "common difference"], 1.0),
    ("Statistics", "Statistical distributions", ["binomial distribution", "normal distribution", "Poisson", "P(X = r)", "mean", "variance", "standard deviation"], 1.0),
    ("Statistics", "Hypothesis testing", ["hypothesis test", "null hypothesis", "alternative hypothesis", "significance level", "critical region", "p-value", "reject H0"], 1.0),
    ("Mechanics", "Kinematics", ["suvat", "displacement-time", "velocity-time", "constant acceleration", "projectile"], 0.9),
    ("Mechanics", "Forces and Newton's laws", ["Newton", "resultant force", "equilibrium", "friction", "normal reaction", "F = ma"], 0.9),
]

_CHEMISTRY_RULES: List[Tuple[str, str, List[str], float]] = [
    ("Physical Chemistry", "Atomic structure", ["electron configuration", "subshell", "orbital", "ionisation energy", "successive ionisation", "quantum number"], 1.0),
    ("Physical Chemistry", "Energetics", ["enthalpy", "Hess", "bond enthalpy", "lattice enthalpy", "Born-Haber", "ΔH", "exothermic", "endothermic", "standard enthalpy of formation"], 1.0),
    ("Physical Chemistry", "Kinetics", ["rate of reaction", "rate constant", "order of reaction", "activation energy", "Arrhenius", "rate equation", "half-life"], 1.0),
    ("Physical Chemistry", "Chemical equilibria", ["Kc", "Kp", "equilibrium constant", "Le Chatelier", "dynamic equilibrium", "yield"], 1.0),
    ("Inorganic Chemistry", "Transition metals", ["transition metal", "complex ion", "ligand", "coordination number", "oxidation state", "colorimetry", "d-orbital", "catalysis"], 1.0),
    ("Organic Chemistry", "Aldehydes and ketones", ["aldehyde", "ketone", "carbonyl", "Fehling", "Tollens", "nucleophilic addition", "2,4-DNPH", "oxidation of aldehyde"], 1.0),
    ("Organic Chemistry", "Amino acids, proteins and DNA", ["amino acid", "peptide bond", "protein", "DNA", "nucleotide", "zwitterion", "isoelectric point"], 1.0),
]

_BIOLOGY_RULES: List[Tuple[str, str, List[str], float]] = [
    ("Biological molecules", "Proteins", ["amino acid", "peptide bond", "primary structure", "secondary structure", "tertiary structure", "enzyme", "active site"], 1.0),
    ("Cells", "Cell structure", ["mitochondria", "ribosome", "endoplasmic reticulum", "Golgi", "cell membrane", "cell wall", "chloroplast", "nucleus"], 1.0),
    ("Genetics", "DNA replication", ["DNA replication", "semi-conservative", "helicase", "polymerase", "template strand", "complementary base pairing"], 1.0),
    ("Energy transfers", "Photosynthesis", ["photosynthesis", "light-dependent", "light-independent", "Calvin cycle", "chlorophyll", "NADPH", "ATP synthesis"], 1.0),
    ("Energy transfers", "Respiration", ["respiration", "glycolysis", "Krebs cycle", "oxidative phosphorylation", "ATP", "NAD", "electron transport chain", "anaerobic"], 1.0),
    ("Ecology", "Ecosystems", ["ecosystem", "food chain", "food web", "trophic level", "producer", "consumer", "decomposer", "biomass"], 1.0),
]

SUBJECT_RULES: Dict[str, List[Tuple[str, str, List[str], float]]] = {
    "physics": _PHYSICS_RULES,
    "chemistry": _CHEMISTRY_RULES,
    "mathematics": _MATHS_RULES,
    "maths": _MATHS_RULES,
    "biology": _BIOLOGY_RULES,
}


def _infer_difficulty(question_text: str, marks: Optional[int]) -> Optional[str]:
    text = question_text.lower()
    marks = marks or 0
    recall_verbs = r"\b(state|name|identify|give|list|write|what is)\b"
    higher_verbs = r"\b(derive|show that|prove|deduce|discuss|evaluate|calculate)\b"
    standard_verbs = r"\b(describe|explain|suggest|compare|outline|sketch)\b"
    has_recall = bool(re.search(recall_verbs, text))
    has_higher = bool(re.search(higher_verbs, text))
    has_standard = bool(re.search(standard_verbs, text))
    if marks == 1 or (has_recall and marks <= 2):
        return "foundation"
    if marks >= 4 or has_higher:
        return "higher"
    if has_standard or 2 <= marks <= 3:
        return "standard"
    return None


@dataclass
class ClassificationResult:
    category: Optional[str]
    subcategory: Optional[str]
    difficulty_level: Optional[str]
    confidence: float
    needs_llm: bool
    subject_mismatch_suspected: bool = False


def classify(
    question_text: str,
    marks: Optional[int],
    subject: str = "physics",
    context: Optional[QuestionContext] = None,
    force_classify: bool = False,
) -> ClassificationResult:
    resolved_subject = subject
    if context is not None:
        resolved_subject = context.subject_rule_override or context.subject or subject

    if context is not None and context.in_mcq_block and not force_classify:
        difficulty = "foundation" if (marks or 0) == 1 else _infer_difficulty(question_text, marks)
        result = ClassificationResult(
            category=None,
            subcategory=None,
            difficulty_level=difficulty,
            confidence=1.0,
            needs_llm=False,
            subject_mismatch_suspected=False,
        )
        context.record_confident_classification()
        return result

    rules = SUBJECT_RULES.get((resolved_subject or "physics").lower().strip(), _PHYSICS_RULES)
    text = question_text.lower()
    scores: Dict[Tuple[str, str], float] = {}
    for cat, subcat, keywords, weight in rules:
        key = (cat, subcat)
        score = sum(weight for kw in keywords if re.search(r"\b" + re.escape(kw.lower()) + r"\b", text))
        if score > 0:
            scores[key] = scores.get(key, 0.0) + score
    difficulty = _infer_difficulty(question_text, marks)
    if not scores:
        result = ClassificationResult(None, None, difficulty, 0.0, True)
    else:
        total = sum(scores.values())
        best = max(scores, key=scores.__getitem__)
        conf = scores[best] / total if total > 0 else 0.0
        result = ClassificationResult(
        category=best[0],
        subcategory=best[1],
        difficulty_level=difficulty,
        confidence=round(conf, 3),
        needs_llm=(conf < CONFIDENCE_THRESHOLD),
    )

    if context is not None:
        if result.needs_llm:
            context.record_llm_fallback()
        else:
            context.record_confident_classification()
        if context.consecutive_llm_fallbacks >= 5:
            result.needs_llm = True
            result.subject_mismatch_suspected = True

    return result
