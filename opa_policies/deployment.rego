package aida.deployment

# Règle 1 - Production nécessite conformité > 50
violation[msg] {
    input.environment == "production"
    input.compliance_score < 50
    msg := sprintf("POLICY_COMPLIANCE_001 - Production interdit avec conformite %d/100 (minimum 50)", [input.compliance_score])
}

# Règle 2 - Risque > 80 bloque tout déploiement
violation[msg] {
    input.risk_score > 80
    msg := sprintf("POLICY_RISK_001 - Risque %d/100 trop eleve (maximum 80)", [input.risk_score])
}

# Règle 3 - DARK_LAUNCH interdit en production
violation[msg] {
    input.strategy == "DARK_LAUNCH"
    input.environment == "production"
    msg := "POLICY_STRATEGY_001 - DARK_LAUNCH interdit en environnement production"
}

# Règle 4 - Vendredi soir
warning[msg] {
    input.day_of_week == 4
    input.hour >= 17
    msg := "POLICY_TIMING_001 - Deploiement vendredi apres 17h - risque d'incident eleve"
}

# Règle 5 - Samedi/Dimanche
warning[msg] {
    input.day_of_week >= 5
    msg := "POLICY_TIMING_002 - Deploiement week-end - equipe reduite disponible"
}

# Règle 6 - CANARY en production sans monitoring
warning[msg] {
    input.strategy == "CANARY"
    input.environment == "production"
    input.has_monitoring == false
    msg := "POLICY_CANARY_001 - CANARY en production sans monitoring actif"
}

# Règle 7 - Heure non standard (après 22h)
warning[msg] {
    input.hour >= 22
    msg := sprintf("POLICY_TIMING_003 - Deploiement hors heures ouvrables (%dh)", [input.hour])
}
