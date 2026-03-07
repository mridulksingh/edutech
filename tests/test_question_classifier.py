from src.utils.question_classifier import classify


def test_particles_atomic_structure():
    text = "An atom of 4He is produced following radioactive decay of 238U. Write an equation."
    r = classify(text, marks=2, subject="physics")
    assert r.category == "Particles and Radiation"
    assert r.confidence >= 0.4


def test_electricity_emf():
    text = "The terminal pd across the battery is 6.2 V. Calculate the emf of the battery."
    r = classify(text, marks=3, subject="physics")
    assert r.category == "Electricity"
    assert r.subcategory == "Electromotive force and internal resistance"
    assert r.difficulty_level == "higher"


def test_shm_circular_motion():
    text = "A block on a turntable at 0.25 m from its centre rotates at 1.8 rad/s. Calculate the time period."
    r = classify(text, marks=2, subject="physics")
    assert r.category == "Further Mechanics and Thermal Physics"


def test_moments():
    text = "The tension in the horizontal cable is 41 N. Calculate the moment of the tension about the hinge."
    r = classify(text, marks=2, subject="physics")
    assert r.category == "Mechanics and Materials"
    assert r.subcategory == "Moments"


def test_waves_refraction():
    text = "Show that the angle of refraction in prism B is about 60 degrees using Snell's law."
    r = classify(text, marks=2, subject="physics")
    assert r.category == "Waves"
    assert r.subcategory == "Refraction, diffraction and interference"


def test_foundation_difficulty():
    text = "State the quark composition of a proton."
    r = classify(text, marks=1, subject="physics")
    assert r.difficulty_level == "foundation"


def test_higher_difficulty():
    text = "Derive an expression for the de Broglie wavelength of an electron accelerated through pd V."
    r = classify(text, marks=4, subject="physics")
    assert r.difficulty_level == "higher"


def test_low_confidence_triggers_llm_flag():
    text = "Suggest one advantage of using this method."
    r = classify(text, marks=2, subject="physics")
    assert r.needs_llm is True


def test_maths_integration():
    r = classify("Find the area under the curve by integrating between x=0 and x=4.", marks=3, subject="mathematics")
    assert r.category == "Pure Mathematics"
    assert r.subcategory == "Integration"
