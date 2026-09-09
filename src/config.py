import logging

logger = logging.getLogger("vitalsync.config")

def get_hr_thresholds(patient_age: int = 45):
    """
    Returns age-adaptive heart rate thresholds: (bradycardia, tachycardia, critical_brady, critical_tachy)
    """
    if patient_age is None or patient_age >= 12:
        return 60, 100, 40, 120
    elif patient_age >= 1:
        return 70, 120, 50, 140
    else:
        return 100, 160, 80, 180
