# Dell iDRAC + Proxmox pour Home Assistant

Intégration HACS pour un serveur **Dell PowerEdge** (testée sur le modèle R630 avec iDRAC8 Enterprise 2.60+) qui tourne sous **Proxmox VE**.

- Toutes les infos matérielles : consommation live, énergie (kWh), températures, ventilateurs, alimentations, disques, RAID, mémoire, CPU, réseau, firmwares, journaux SEL et Lifecycle.
- Pilotage : alimentation, LED d'identification, **ventilateurs en manuel** avec sécurité de température, prochain démarrage, maintenance iDRAC.
- **Écran LCD en façade** : un menu choisit ce qui s'affiche (conso live, températures, VMs actives...) ou un message perso tapé dans HA.
- Proxmox : charge de l'hôte, RAM, stockages, et pour chaque VM/LXC son état, CPU, RAM, réseau, avec marche/arrêt.

Tout se configure dans l'interface de HA, sans YAML.

---

## 1. Préparer l'iDRAC

1. **Firmware 2.60 ou plus récent** (iDRAC > Vue d'ensemble > Contrôleur iDRAC). Une version plus ancienne n'a pas de Redfish complet.
2. **Activer l'IPMI sur LAN** : *Paramètres iDRAC > Réseau > Paramètres IPMI > Activer IPMI sur LAN*. Le niveau de privilège doit être *Administrateur*.
   L'IPMI sert aux ventilateurs et de secours pour l'écran LCD. Sans lui, tout le reste fonctionne quand même.
3. Idéalement, crée un **utilisateur dédié** à HA (*Paramètres iDRAC > Utilisateurs*) avec le rôle *Administrateur* et l'IPMI LAN autorisé (le rôle administrateur est nécessaire pour l'écran et les ventilateurs).

## 2. Préparer Proxmox (jeton API)

Sur le shell du nœud Proxmox :

```bash
pveum user add homeassistant@pve --comment "Home Assistant"
```

```bash
pveum role add HomeAssistant -privs "Sys.Audit VM.Audit VM.PowerMgmt Datastore.Audit"
```

```bash
pveum aclmod / -user homeassistant@pve -role HomeAssistant
```

```bash
pveum user token add homeassistant@pve ha --privsep 0
```

La dernière commande affiche le **secret du jeton une seule fois** : garde-le pour l'étape suivante. L'ID du jeton est `homeassistant@pve!ha`.

Pour la lecture seule (sans démarrer ni arrêter les VMs), retire `VM.PowerMgmt` du rôle.

## 3. Installer avec HACS

1. HACS > menu ⋮ > **Dépôts personnalisés** > ajoute `https://github.com/maringouin10/serveur-mom-ha`, catégorie **Intégration**.
2. Installe **Dell iDRAC + Proxmox** puis **redémarre Home Assistant**.
3. *Paramètres > Appareils et services > Ajouter une intégration > Dell iDRAC + Proxmox*.
4. Étape 1 : adresse, utilisateur et mot de passe de l'iDRAC. Étape 2 : Proxmox (décoche la case si tu n'en veux pas).

### Options

*Paramètres > Appareils et services > Dell iDRAC + Proxmox > Configurer* :

| Option | Défaut | Rôle |
|---|---|---|
| Rafraîchissement live | 30 s | Conso, températures, ventilateurs, Proxmox |
| Rafraîchissement inventaire | 600 s | Disques, mémoire, firmwares, journaux |
| Sécurité ventilateurs | activée | Remet le mode auto Dell si trop chaud |
| Seuil de sécurité | 75 °C | Température du CPU le plus chaud |

---

## Ce qui est créé

Quatre types d'appareils : le **serveur Dell**, l'**hôte Proxmox**, et **un appareil par VM ou LXC**.

### Serveur Dell

| Type | Entités |
|---|---|
| Énergie | Consommation (W), min / max / moyenne sur l'intervalle iDRAC, **Énergie (kWh)** utilisable dans le tableau Énergie |
| Températures | Chaque sonde iDRAC (entrée, sortie, CPU1, CPU2...) + « CPU le plus chaud » |
| Ventilateurs | Vitesse de chaque ventilateur (tr/min), redondance |
| Alimentations | Puissance entrée / sortie, tension, courant, problème, redondance |
| Stockage | État de chaque disque, durée de vie restante (SSD), prédiction de panne, état des volumes RAID |
| Inventaire | Processeurs, mémoire (détail de chaque barrette en attributs), BIOS, firmware iDRAC, inventaire des firmwares, Service Tag |
| Journaux | Dernier événement SEL et Lifecycle (les 15 derniers en attributs) |
| Réseau | Lien de chaque carte réseau |
| Santé | Santé du système, problème système, problème iDRAC |

### Commandes

| Entité | Action |
|---|---|
| Interrupteur *Alimentation serveur* | Marche / arrêt propre de l'OS |
| Boutons | Démarrer, arrêt propre, arrêt forcé, redémarrage propre ou forcé, cycle d'alimentation, NMI (masqué par défaut) |
| Interrupteur *LED d'identification* | Fait clignoter le voyant bleu à l'avant et à l'arrière |
| Interrupteur *Ventilateurs en manuel* | Activé : vitesse fixée par HA. Désactivé : contrôle auto Dell |
| Curseur *Vitesse ventilateurs* | 0 à 100 %. Le régler passe automatiquement en manuel |
| Liste *Prochain démarrage* | PXE, BIOS, Lifecycle Controller, CD virtuel... pour le prochain démarrage uniquement |
| Boutons maintenance | Vider le journal SEL, redémarrer l'iDRAC, rafraîchir l'inventaire |

### Écran LCD

- **Liste « Écran LCD »** : Défaut Dell, Éteint, Texte perso, Conso live, Conso + température entrée, Température entrée, Températures CPU, Nom d'hôte, Service Tag, et avec Proxmox : CPU/RAM Proxmox, VMs actives.
  Dans les modes de stats, l'écran se met à jour tout seul à chaque rafraîchissement, et seulement si le texte change.
- **Texte « Texte écran LCD »** : ce que tu tapes s'affiche aussitôt (et passe en mode Texte perso).
- L'écran n'affiche que l'ASCII : les accents sont retirés automatiquement (« Été » devient « Ete »). 62 caractères maximum.

### Services

```yaml
# Message perso depuis une automatisation
action: dell_idrac.set_lcd_text
data:
  text: "Sauvegarde en cours"

# Ventilateurs à 20 %
action: dell_idrac.set_fan_speed
data:
  speed: 20

# Rendre la main à l'iDRAC
action: dell_idrac.fan_auto
```

Exemple : afficher un message quand une sauvegarde tourne, puis revenir à la conso.

```yaml
automation:
  - alias: "LCD : sauvegarde"
    triggers:
      - trigger: state
        entity_id: input_boolean.sauvegarde
    actions:
      - if: "{{ trigger.to_state.state == 'on' }}"
        then:
          - action: dell_idrac.set_lcd_text
            data: { text: "Sauvegarde..." }
        else:
          - action: select.select_option
            target: { entity_id: select.dell_r630_ecran_lcd }
            data: { option: power }
```

(Vérifie le nom exact de l'entité `select` dans ton installation.)

---

## Ventilateurs : à lire

- Les commandes ventilateurs passent par les commandes IPMI OEM de Dell (`0x30 0x30`). Elles fonctionnent sur le R630 et les autres 13G (iDRAC8). Dell les a retirées des firmwares iDRAC9 récents (14G et plus).
- **Garde-fou** : en mode manuel, si le CPU le plus chaud atteint le seuil (75 °C par défaut), l'intégration remet le mode auto Dell, crée une notification et envoie l'événement `dell_idrac_fan_safety`. Une vitesse manuelle est aussi refusée tant que le seuil est dépassé.
- Le mode manuel est conservé après un redémarrage de HA (l'iDRAC le garde de toute façon).

## Dépannage

- **« Impossible de joindre l'iDRAC »** : vérifie que HA peut joindre l'iDRAC en HTTPS (port 443). Le certificat auto-signé est accepté si « Vérifier le certificat SSL » est décoché.
- **« L'IPMI sur LAN ne répond pas »** : active-le dans l'iDRAC (étape 1) et vérifie que le port UDP 623 est ouvert. Tu peux aussi décocher l'option IPMI.
- **L'écran ne change pas** : l'intégration essaie d'abord Redfish (attributs `LCD.1.*`), puis l'IPMI. Télécharge les diagnostics (*Appareil > ⋮ > Télécharger les diagnostics*, mots de passe masqués) pour voir ce que l'iDRAC renvoie.
- **Peu de disques ou de journaux** : ces ressources Redfish varient selon la version du firmware iDRAC8. Mettre à jour vers la dernière version 2.8x donne le plus d'infos.

Logs détaillés :

```yaml
logger:
  logs:
    custom_components.dell_idrac: debug
```

## Développement

```bash
pip install pytest-homeassistant-custom-component pyghmi
```

```bash
pytest
```

Les tests lancent un vrai Home Assistant avec un faux iDRAC8 et un faux Proxmox.
