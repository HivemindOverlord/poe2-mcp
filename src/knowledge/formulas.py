"""
PoE2 Calculation Formulas

This module provides calculation formulas for Claude to use when analyzing builds.
MCP provides the formulas; Claude performs the calculations.

Each entry lists its sources where they were checked: game files first, then Path of Building.
"""

import re
from typing import Any, Dict, List, Optional

# =============================================================================
# FORMULA DEFINITIONS
# =============================================================================

FORMULAS: Dict[str, Dict[str, Any]] = {
    # =========================================================================
    # DPS CALCULATIONS
    # =========================================================================
    "dps": {
        "name": "Damage Per Second (DPS) of Hits",
        "formula": "DPS = sum over damage types(Base × (1 + sum(Increased%)) × product(1 + More%) × Enemy_Taken) × Crit_Factor × Hit_Chance × Hits_Per_Second",
        "expanded": """
STEP 1 - base damage of each type
  Attack:  Base = (Weapon_Damage + Added_Attack_Damage) × Skill_Damage%
  Spell:   Base = Gem_Damage + Added_Spell_Damage      (weapon damage does not count)
  Then apply conversion and 'gain as extra' (get_formula 'conversion').
  Average of a roll = (Min + Max) / 2;  Lucky damage = (Min + 2 × Max) / 3
  'More minimum' or 'more maximum' damage changes only Min or only Max: apply it before averaging

STEP 2 - for EACH damage type
  Hit[type] = Base[type] × (1 + sum(Increased%)) × product(1 + More%) × Enemy_Taken[type]
  Enemy_Taken = (1 - Enemy_Resistance after Penetration) × (1 + Increased_Damage_Taken)
  Only modifiers that apply to that type and to the skill count.

STEP 3 - add the types together, then
  DPS = Hit × Crit_Factor × Hit_Chance × Hits_Per_Second
  Crit_Factor     = 1 + Crit_Chance × Crit_Damage_Bonus
  Hits_Per_Second = Uses_Per_Second × Hits_Per_Use
""",
        "variables": {
            "Skill_Damage%": "The attack skill's own multiplier at its gem level: 'Attack Damage: 265% of base' in `inspect_spell_gem`. Spells have none",
            "Weapon_Damage": "The weapon's damage after its own quality and local modifiers",
            "Increased%": "All 'increased' modifiers are ADDITIVE with each other",
            "More%": "Each 'more' modifier is MULTIPLICATIVE (applied separately), supports included",
            "Enemy_Taken": "See get_formula 'penetration'. Shock counts as Increased_Damage_Taken",
            "Crit_Chance": "0.0 to 1.0 (see get_formula 'crit')",
            "Crit_Damage_Bonus": "Default +100% = 1.0",
            "Hit_Chance": "Attacks: see get_formula 'accuracy'. Spells: 1",
            "Uses_Per_Second": "Attack or cast speed; not more than the Cooldown or reload allows",
            "Hits_Per_Use": "1 unless one use hits the same target more than once (Aftershocks, several projectiles)",
        },
        "calculation_order": [
            "1. Base damage of each type; for attacks multiply by the Skill_Damage%",
            "2. Conversion and 'gain as extra'",
            "3. Sum the 'increased' modifiers of each type and multiply once",
            "4. Multiply by each 'more' modifier separately",
            "5. Multiply by what the enemy takes of that type, then add the types",
            "6. Multiply by the crit factor, hit chance, uses per second and hits per use",
        ],
        "key_rules": [
            "Do not leave out Skill_Damage% or Enemy_Taken: they change the result the most",
            "'Increased' modifiers ADD together, then multiply once",
            "'More' modifiers each MULTIPLY separately",
            "100% increased + 50% increased = 150% increased (one 2.5× multiplier)",
            "50% more + 30% more = 1.5 × 1.3 = 1.95× (two separate multipliers)",
            "Dual Wielding: work out each weapon and take the average, unless the skill hits with both at once",
            "This is for Hits only: use 'dot' for skills that deal damage over time and 'ailment' for Ignite, Bleeding and Poison",
            "To compare two options, everything that stays the same cancels out: compare only the factors that change",
            "For a whole build use `pob_get_calcs`; it knows conditions and exceptions this formula does not",
        ],
        "example": {
            "scenario": "Attack skill with 265% Skill Damage, weapon 40-60 physical, 10 added physical, 200% increased, 50% more and 30% more, enemy takes 90% of physical, 50% crit chance, +100% Critical Damage Bonus, 95% hit chance, 2 attacks per second",
            "calculation": """
Weapon average: (40 + 60) / 2 = 50
Base: (50 + 10) × 2.65 = 159
Increased: 159 × (1 + 2.0) = 477
More: 477 × 1.5 × 1.3 = 930.15
Enemy takes: 930.15 × 0.90 = 837.1
Crit factor: 1 + 0.5 × 1.0 = 1.5
DPS: 837.1 × 1.5 × 0.95 × 2 = 2385.7
""",
            "result": "2,386 DPS",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Lucky' (rolled twice, the better result used)",
            "Per PoB: src/Modules/CalcOffence.lua, base hit damage loop, calcDamage and AverageHit / TotalDPS blocks — Path of Building Community (MIT, (c) 2016 David Gowor), commit 60e8e7c4b",
        ],
    },
    # =========================================================================
    # EFFECTIVE HP
    # =========================================================================
    "ehp": {
        "name": "Effective Hit Pool (EHP)",
        "formula": "EHP = Life × (1 / (1 - Total_Damage_Reduction))",
        "expanded": """
For physical damage:
EHP_Physical = Life / (1 - Armor_Reduction) / (1 - Other_Phys_Reduction)

For elemental damage:
EHP_Elemental = Life / (1 - Resistance/100)

Combined (approximate):
EHP ≈ Life × Armor_Factor × Resistance_Factor × Other_Mitigation
""",
        "variables": {
            "Life": "Maximum life pool",
            "Armor_Reduction": "Physical damage reduction from armor (vs specific hit size)",
            "Resistance": "Elemental resistance (maximum 75% by default, 90% at most)",
            "Other_Mitigation": "Additional damage reduction sources (e.g. damage taken modifiers)",
        },
        "calculation_order": [
            "1. Calculate armor reduction for expected hit size",
            "2. Calculate resistance reduction",
            "3. Calculate other mitigation layers",
            "4. Combine multiplicatively: EHP = Life / ((1-r1) × (1-r2) × ...)",
        ],
        "key_rules": [
            "Damage reduction sources are multiplicative, not additive",
            "50% reduction + 50% reduction = 75% total (not 100%)",
            "Formula: 1 - (1-0.5) × (1-0.5) = 1 - 0.25 = 0.75",
            "Armor effectiveness varies by hit size",
            "Maximum resistance is 75% by default; modifiers can raise it to 90% at most",
        ],
        "example": {
            "scenario": "3000 life, 50% armor reduction (vs 1000 hit), 75% fire resistance",
            "calculation": """
Physical EHP vs 1000 hit:
EHP = 3000 / (1 - 0.50) = 3000 / 0.50 = 6000

Fire EHP:
EHP = 3000 / (1 - 0.75) = 3000 / 0.25 = 12000
""",
            "result": "6,000 Physical EHP / 12,000 Fire EHP",
        },
    },
    # =========================================================================
    # ARMOR
    # =========================================================================
    "armor": {
        "name": "Armor Physical Damage Reduction",
        "formula": "Reduction = Armor / (Armor + 10 × Incoming_Damage)",
        "expanded": """
Physical Damage Reduction = Armor / (Armor + 10 × Hit)
Capped at 90% maximum

Rule of thumb:
- 5× hit in armor = 33% reduction
- 10× hit in armor = 50% reduction
- 20× hit in armor = 66% reduction
""",
        "variables": {
            "Armor": "Total armor rating",
            "Incoming_Damage": "Size of the physical hit before reduction",
            "Reduction": "Percentage of physical damage mitigated (0.0 to 0.9)",
        },
        "key_rules": [
            "By default Armour applies only to Physical damage",
            "It is more effective against small hits than against big ones",
            "90% cap on damage reduction",
            "Only reduces HITS, not DoT (bleed, etc.)",
            "Works against physical spells too",
            "Formula changed from 12× to 10× in patch 0.1.1",
        ],
        "reference_table": """
Hit Size | Armor for 50% | Armor for 66%
---------|---------------|---------------
100      | 1,000         | 2,000
500      | 5,000         | 10,000
1,000    | 10,000        | 20,000
2,000    | 20,000        | 40,000
5,000    | 50,000        | 100,000
""",
        "example": {
            "scenario": "10,000 armor vs 1,000 physical hit",
            "calculation": """
Reduction = 10000 / (10000 + 10 × 1000)
         = 10000 / (10000 + 10000)
         = 10000 / 20000
         = 0.50 (50%)

Damage taken = 1000 × (1 - 0.50) = 500
""",
            "result": "50% reduction, 500 damage taken",
        },
    },
    # =========================================================================
    # RESISTANCE
    # =========================================================================
    "resistance": {
        "name": "Elemental Resistance",
        "formula": "Damage_Taken = Incoming × (1 - Resistance/100)",
        "expanded": """
R = min(sum of all resistance sources, Max_Res)
Effective Resistance = max(R - Penetration, 0%) when R is above 0%, otherwise R

Where:
- Max_Res = 75% default, can be increased to 90% cap
- Penetration = the attacker's penetration; it affects Hits only and stops at 0%
""",
        "variables": {
            "Resistance": "Total elemental resistance percentage",
            "Max_Resistance": "Maximum resistance (75% default, 90% hard cap)",
            "Penetration": "Enemy resistance penetration",
            "Exposure": "Debuff of -30% by default; only the strongest Exposure of a type counts (per PoB CalcPerform.lua)",
        },
        "key_rules": [
            "Default cap is 75%",
            "Hard cap is 90% (cannot exceed)",
            "Negative resistance means taking MORE damage",
            "Elemental resistances carry an area-level penalty: -10% from area level 16, "
            "-20% from 33, -30% from 45, -40% from 54, -50% from 60, -60% from 65 (maps) "
            "(resistancepenaltyperarealevel.datc64)",
            "-60% chaos resistance = 160% chaos damage taken",
            "Penetration applies after the maximum is taken and cannot push resistance below 0%",
            "Raising maximum resistance from 75% to 76% means 4% less damage taken (25% -> 24%)",
        ],
        "reference_table": """
Resistance | Damage Multiplier | EHP Multiplier
-----------|-------------------|----------------
-60%       | 1.60× (160%)      | 0.625×
0%         | 1.00× (100%)      | 1.0×
50%        | 0.50× (50%)       | 2.0×
75%        | 0.25× (25%)       | 4.0×
80%        | 0.20× (20%)       | 5.0×
90%        | 0.10× (10%)       | 10.0×
""",
        "example": {
            "scenario": "1000 fire damage hit, 75% fire resistance",
            "calculation": """
Damage = 1000 × (1 - 75/100)
       = 1000 × (1 - 0.75)
       = 1000 × 0.25
       = 250 fire damage taken
""",
            "result": "250 fire damage taken (75% mitigated)",
        },
    },
    # =========================================================================
    # LEECH
    # =========================================================================
    "leech": {
        "name": "Leech (Life, Mana, Energy Shield)",
        "formula": "Leech = min(Hit, 40000) × Type_Share × Leech% × (1 - Monster_Leech_Resistance), recovered over 1 second",
        "expanded": """
Type_Share  = share of the hit that is the leeched damage type (1 if all damage leeches)
Leech       = min(Hit, 40000) × Type_Share × Leech% × (1 + Increased_Leech_Amount) × (1 - Monster_Leech_Resistance)
Duration    = 1 second / (1 + Faster_Leech)
Leech/sec   = Leech / Duration × min(Hits_Per_Second × Duration, 1)

Only ONE instance of Leech per resource recovers at a time, so hits do not stack.
""",
        "variables": {
            "Hit": "Damage the hit dealt, after the monster's mitigation; at most 40,000 counts",
            "Leech%": "For example '10% of Physical Attack Damage Leeched as Life' = 0.10",
            "Monster_Leech_Resistance": "Depends on monster level, see the table",
            "Increased_Leech_Amount": "Modifiers to the amount of Life/Mana Leeched",
            "Faster_Leech": "'Leech Life X% faster': same amount in less time",
        },
        "calculation_order": [
            "1. Take the damage dealt, and count at most 40,000 of it",
            "2. Keep only the share of the damage type the modifier leeches",
            "3. Multiply by Leech% and by modifiers to the amount leeched",
            "4. Multiply by (1 - Monster_Leech_Resistance)",
            "5. Spread it over 1 second (less with faster Leech)",
        ],
        "key_rules": [
            "You recover from a single instance of Leech per resource at a time",
            "Hitting more often than once per Leech duration gives almost no extra Leech",
            "Bigger hits give more Leech, up to 40,000 damage",
            "Life Leech is removed when Life is filled, unless a modifier says otherwise",
            "Monster Leech Resistance is very high in endgame: 92% at monster level 80",
            "PoE1's '2% of maximum Life per instance' and '20% of maximum Life' caps do not exist in PoE2",
        ],
        "reference_table": """
Monster level | Leech Resistance | 40,000 hit with 10% Leech
--------------|------------------|--------------------------
30            | 0%               | 4,000
50            | 60.38%           | 1,585
65            | 78.84%           | 846
70            | 84.32%           | 627
75            | 88.67%           | 453
80            | 92.04%           | 318
85            | 94.60%           | 216
""",
        "example": {
            "scenario": "5,000 physical damage hit, 10% of Physical Damage Leeched as Life, level 80 monster, 2 hits per second",
            "calculation": """
Leech = 5000 × 0.10 × (1 - 0.9204) = 39.8 Life
Duration = 1 second, so the second hit replaces the first instead of adding to it
""",
            "result": "About 40 Life per second, however fast you hit",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Life Leech' (over one second, 40,000 damage, single instance, removed when Life is filled)",
            "Game: gameconstants.datc64 EffectiveMaxDamageForLeech = 40000; defaultmonsterstats.datc64 LeechResistance",
            "Per PoB: src/Modules/CalcOffence.lua, Leech (per-hand) and Leech (combined) blocks — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
        ],
    },
    # =========================================================================
    # SPIRIT
    # =========================================================================
    "spirit": {
        "name": "Spirit Reservation",
        "formula": "Available_Spirit = Total_Spirit - sum(Reserved_Spirit)",
        "expanded": """
Total_Spirit    = (Quest_Spirit + Gear_Spirit + Passive_Spirit) × (1 + Increased_Spirit)
Reserved_Spirit = round((Skill_Spirit × Support_Multiplier) × (1 + Increased_Reservation) / (1 + Reservation_Efficiency))
                  worked out for each Persistent skill, then added up
""",
        "variables": {
            "Quest_Spirit": "Permanent campaign rewards: +30, +30 and +40, so 100 once all are done",
            "Gear_Spirit": "For example Sceptres, and Spirit modifiers on Amulets and Body Armours",
            "Passive_Spirit": "Spirit from the passive tree and ascendancy",
            "Skill_Spirit": "The gem's Spirit Reservation, plus any Spirit its Supports add (see inspect_spell_gem)",
            "Reservation_Efficiency": "Sum of 'increased Reservation Efficiency' modifiers",
        },
        "key_rules": [
            "You cannot reserve more Spirit than you have",
            "Characters have no Spirit from level or class: it starts at 0",
            "Reservation Efficiency divides: 25% increased efficiency turns 30 Spirit into 24, not 22.5",
            "Each skill's reservation is rounded to a whole number",
            "The two Weapon Sets can have different amounts of Spirit",
        ],
        "example": {
            "scenario": "All campaign Spirit (100), +50 Spirit from gear, Herald of Ash (30) and Wolf Pack (60), 25% increased Reservation Efficiency",
            "calculation": """
Total_Spirit = 100 + 50 = 150
Herald of Ash = 30 / 1.25 = 24
Wolf Pack     = 60 / 1.25 = 48
Available = 150 - 24 - 48 = 78
""",
            "result": "78 Spirit available for more skills",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Spirit' and 'Reservation'; grantedeffectsperlevel.datc64 Spirit reservation (Herald of Ash 30, Wolf Pack 60)",
            "Per PoB: src/Modules/CalcDefence.lua reservation block, src/Modules/CalcSetup.lua (base Spirit 0), src/Data/QuestRewards.lua — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
        ],
    },
    # =========================================================================
    # STUN
    # =========================================================================
    "stun": {
        "name": "Light Stun and Heavy Stun",
        "formula": "Light_Stun_Chance = Damage_Dealt / Stun_Threshold × Stun_Bonuses  (below 15% counts as 0%)",
        "expanded": """
LIGHT STUN (a chance on every hit, against players and monsters)
  Light_Stun_Chance = min(Damage_Dealt / Stun_Threshold × Stun_Bonuses, 100%)
  A chance below 15% is treated as 0%
  Your Stun_Threshold = (maximum Life + added Stun Threshold) × (1 + Increased_Stun_Threshold)

HEAVY STUN (a bar on the monster that fills with each hit)
  Buildup = 0.58 × Damage_Dealt / Poise_Threshold × Stun_Bonuses × (1 + Increased_Stun_Buildup)
  Heavy Stun when the bar reaches 100%. Hits_Needed = ceil(1 / Buildup), ignoring decay

Stun_Bonuses multiply together:
  Your hits:     Physical damage × 1.5, Melee × 1.5
  Monster hits:  Physical damage × 2.0, Melee × 1.33
""",
        "variables": {
            "Damage_Dealt": "Damage the hit deals, after mitigation. The Physical bonus counts only for the Physical part",
            "Stun_Threshold": "Yours equals your maximum Life by default",
            "Poise_Threshold": "The monster's threshold for Heavy Stun, set by its level (table below)",
            "Increased_Stun_Buildup": "Sum of your 'increased Stun Buildup' modifiers",
        },
        "key_rules": [
            "The chance is linear: a hit equal to the whole Stun Threshold always Light Stuns",
            "Stuns depend on damage dealt, so mitigation also protects you from Stun",
            "Players usually cannot be Heavy Stunned, except while blocking with a raised Shield, Parrying or riding a mount",
            "Heavy Stunned monsters are harder to Heavy Stun again for a short time",
            "Unique monsters have 6 times the Poise Threshold; bosses have more on top",
            "Primed for Stun: 40% bar on Normal, 50% Magic, 60% Rare, 70% Unique monsters",
        ],
        "reference_table": """
Monster level | Poise_Threshold (Normal monster)
--------------|---------------------------------
50            | 4,387
65            | 26,703
70            | 53,405
75            | 106,973
80            | 213,635
85            | 271,810
""",
        "example": {
            "scenario": "You have 3,000 Life; a monster's melee hit deals 500 physical damage to you. You then deal 40,000 physical melee damage to a level 80 Normal monster",
            "calculation": """
Light Stun on you: 500 / 3000 × 2.0 × 1.33 = 44%
  (a 500 fire spell hit: 500 / 3000 = 16.7%; a 400 one: 13.3%, which counts as 0%)
Heavy Stun buildup: 0.58 × 40000 / 213635 × 1.5 × 1.5 = 24.4% per hit
""",
            "result": "44% chance to be Light Stunned; the monster is Heavy Stunned on the 5th hit",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Stun', 'Light Stun', 'Heavy Stun', 'Stun Threshold', 'Primed for Stun'",
            "Game: gameconstants.datc64 LightStunMinimumChance = 15, HeavyStunDamageScale = 0.58; defaultmonsterstats.datc64 PoiseThreshold",
            "The game's 'Stun Threshold' text says 10% where 'Light Stun' and the constant say 15%; 15% is used here",
            "Per PoB: src/Modules/CalcOffence.lua poise buildup block, src/Modules/CalcDefence.lua StunThreshold, src/Modules/ConfigOptions.lua (Unique +500% more Poise Threshold) — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
        ],
    },
    # =========================================================================
    # CRITICAL STRIKES
    # =========================================================================
    "crit": {
        "name": "Critical Hit",
        "formula": "Crit_DPS_Factor = 1 + Crit_Chance × Crit_Damage_Bonus   (default bonus +100%)",
        "expanded": """
Crit_Chance = min(100%, round_0.01%((Base_Crit + Added_Crit) × (1 + Sum_Increased) × Product_More))
Crit_DPS_Factor = 1 + Crit_Chance × Crit_Damage_Bonus

Crit_Damage_Bonus defaults to +100% (a crit deals twice the damage).

Rerolling (Lucky / Bifurcated / Inevitable):
  Lucky:       Crit_Chance' = 1 - (1 - Crit_Chance)^2
  Inevitable:  re-roll until it crits; each re-roll gives 50% less bonus, so
               Factor = 1 + Bonus × (c + 0.5 × c × (1 - c))
""",
        "variables": {
            "Base_Crit": "Skill base crit (spells, listed per gem level) or the weapon's base crit (attacks)",
            "Added_Crit": "Flat additions such as '+1% to Critical Hit Chance'",
            "Sum_Increased": "Sum of all 'increased Critical Hit Chance' modifiers (additive)",
            "Product_More": "Product of 'more Critical Hit Chance' multipliers",
            "Crit_Damage_Bonus": "+100% by default; raised by 'Critical Damage Bonus' modifiers",
        },
        "key_rules": [
            "Critical Hits deal +100% extra damage by default (game definition), not 150% as in PoE1",
            "Increased crit chance multiplies base crit: 100% increased on 7% base = 14%",
            "Crit chance is capped at 100%",
            "Crit chance is rounded to 0.01% because the game rolls an integer permyriad (per PoB)",
            "Lucky crit chance rolls twice and keeps the better roll: 1 - (1 - c)^2",
            "Bifurcated: two rolls; one success is a crit, two successes apply the Critical Damage Bonus twice (game definition)",
            "Inevitable: re-rolls until it crits, with 50% less Critical Damage Bonus per re-roll (game definition)",
            "Damage over time and Ailments do not crit",
        ],
        "reference_table": """
Crit Chance | Crit Damage Bonus | DPS Factor
------------|-------------------|-----------
5%          | +100% (default)   | 1.05×
25%         | +100%             | 1.25×
50%         | +100%             | 1.50×
50%         | +150%             | 1.75×
100%        | +100%             | 2.00×
100%        | +200%             | 3.00×
""",
        "example": {
            "scenario": "Arc at gem level 20 (9% base crit), 100% increased crit chance, +50% Critical Damage Bonus",
            "calculation": """
Crit Chance = 9% × (1 + 1.00) = 18%
Bonus = 100% default + 50% = 150%
DPS Factor = 1 + 0.18 × 1.5 = 1.27
""",
            "result": "18% crit chance, 1.27× damage multiplier",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Critical Hits' and 'Critical Damage Bonus' (+100% default), 'Bifurcated Critical Hits', 'Inevitable Critical Hits', 'Rerolling Critical Hit Chance'",
            "Game: grantedeffectstatsetsperlevel.datc64 crit column (Arc L20 = 900 = 9.00%)",
            "Per PoB: src/Modules/CalcOffence.lua crit-chance block (permyriad rounding, Lucky, Inevitable re-roll sum) — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
        ],
    },
    # =========================================================================
    # PENETRATION / EXPOSURE
    # =========================================================================
    "penetration": {
        "name": "Penetration and Exposure",
        "formula": "R = Res - Exposure;  Hit_Res = max(R - Pen, 0%) if R > 0% else R",
        "expanded": """
Resistance the enemy has:      R = Base_Res + Res_Mods - Exposure      (may go below 0%)
Resistance a HIT is checked against:
    Hit_Res = max(R - Penetration, 0%)   when R > 0%
    Hit_Res = R                          when R <= 0%
Resistance damage over time and Ailments are checked against: R (no Penetration)

Damage multiplier = 1 - Res / 100     (negative resistance means more damage)
""",
        "variables": {
            "Base_Res": "Enemy's resistance to the damage type",
            "Exposure": "-30% resistance by default, 15/30/50% less effect on Magic/Rare/Unique enemies",
            "Penetration": "Lowers the resistance your Hits are calculated against",
        },
        "key_rules": [
            "Penetration lowers resistance only down to 0% by default; excess is wasted",
            "A resistance already at or below 0% is not changed by Penetration",
            "Penetration affects only Hits: Ignite, Poison, Bleed and skill DoT ignore it",
            "Exposure and other resistance reductions change the enemy's actual resistance, can make it negative, and do affect DoT and Ailments",
            "Order: resistance modifiers and Exposure first, then Penetration for the Hit",
        ],
        "example": {
            "scenario": "Boss with 50% fire resistance, Exposure (-30%, 50% less on Unique = -15%), 30% fire penetration",
            "calculation": """
R = 50% - 15% = 35%
Hit_Res = max(35% - 30%, 0%) = 5%   -> hits deal 95%
Ignite  checks R = 35%             -> ignite deals 65%
""",
            "result": "Hits 0.95×, Ignite 0.65×",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Penetration' (0% minimum, Hits only, not Ailments) and 'Exposure' (-30%, can go negative, rarity scaling)",
            "Per PoB: src/Modules/CalcOffence.lua calcPenResist / calcHitResist — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
            "Implemented in src/calculator/spell_dps_calculator.py penetrated_resistance()",
        ],
    },
    # =========================================================================
    # AREA OF EFFECT
    # =========================================================================
    "area": {
        "name": "Area of Effect and Radius",
        "formula": "Radius = floor(Base_Radius × floor(100 × sqrt(Area_Mod)) / 100)",
        "expanded": """
Area_Mod = floor((100 + Sum_Increased_Area%) × (100 × Product_More_Area) / 100) / 100
Radius_Percent = floor(100 × sqrt(Area_Mod))
Radius_Percent = floor(Radius_Percent × Radius_Mod)     (final radius modifiers, if any)
Radius = floor(Base_Radius × Radius_Percent / 100)

Radius is in game units; 10 units = 1 metre.
""",
        "variables": {
            "Base_Radius": "The skill's base radius in units",
            "Sum_Increased_Area": "Sum of 'increased Area of Effect' modifiers",
            "Product_More_Area": "Product of 'more Area of Effect' multipliers",
            "Radius_Mod": "Modifiers that change radius directly, applied after area is converted",
        },
        "key_rules": [
            "Area of Effect scales area; radius grows with its square root",
            "100% increased Area of Effect = about 41% larger radius (sqrt 2)",
            "Each step rounds down, so small modifiers can fail to add a unit",
        ],
        "reference_table": """
Increased Area | Radius multiplier
---------------|------------------
+25%           | 1.11×
+50%           | 1.22×
+100%          | 1.41×
+200%          | 1.73×
+300%          | 2.00×
""",
        "example": {
            "scenario": "Skill with 24-unit base radius and 50% increased Area of Effect",
            "calculation": """
Area_Mod = floor(150 × 100 / 100) / 100 = 1.50
Radius_Percent = floor(100 × sqrt(1.5)) = floor(122.47) = 122
Radius = floor(24 × 122 / 100) = floor(29.28) = 29 units (2.9 m)
""",
            "result": "29-unit radius",
        },
        "sources": [
            "Per PoB: src/Modules/CalcOffence.lua calcAreaMod / calcRadius — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
        ],
    },
    # =========================================================================
    # DAMAGE CONVERSION
    # =========================================================================
    "conversion": {
        "name": "Damage Conversion and 'Gain as Extra'",
        "formula": "Final[B] = (Base[B] + Base[A] × Converted_A_to_B% + Base[A] × Gained_as_B%) × (1 + Increased[B]) × More[B]",
        "expanded": """
Conversion happens on base damage, before 'increased' and 'more' modifiers, in two steps:
  1. Conversion built into the skill
  2. Conversion from everything else (gear, passives, supports), applied to the result of step 1

What stays behind:  Base[A] × (1 - total conversion away from A)
What arrives as B is B damage: it uses B's modifiers and NO LONGER uses A's modifiers.

'Gain X% of A as Extra B' adds B damage and leaves A unchanged.
""",
        "variables": {
            "Base[A], Base[B]": "Base damage of each type, including added damage",
            "Converted_A_to_B%": "Part of A turned into B",
            "Gained_as_B%": "Extra B damage, as a part of A",
            "Increased[B]": "Every 'increased' modifier that applies to B, including general ones (Elemental, Attack, Spell, all damage)",
        },
        "key_rules": [
            "Converted damage scales ONLY with modifiers to its new type (PoE1 used both types; PoE2 does not)",
            "Any type can convert to any other: Fire to Cold and Chaos to Cold both work, there is no fixed order",
            "Modifiers to all damage, Attack damage and so on still apply after conversion",
            "If conversions from one type add up to more than 100% within a step, they are scaled down to 100%",
            "Converted Fire damage no longer Ignites; it causes the new type's Ailments instead",
            "Damage over time cannot be converted",
        ],
        "example": {
            "scenario": "100 physical, 50% converted to cold, 50% increased Physical Damage, 100% increased Cold Damage",
            "calculation": """
Physical: 100 × (1 - 0.50) = 50 base  -> 50 × (1 + 0.50) = 75
Cold:     100 × 0.50       = 50 base  -> 50 × (1 + 1.00) = 100
(the 50% increased Physical Damage does not apply to the cold part)
Total: 75 + 100 = 175
""",
            "result": "175 total damage (75 physical + 100 cold)",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Damage Conversion' (new type's modifiers only, two steps, no damage over time)",
            "Per PoB: src/Modules/CalcOffence.lua processDamageConversion and calcDamage — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
        ],
    },
    # =========================================================================
    # AILMENTS
    # =========================================================================
    "ailment": {
        "name": "Ailments (Ignite, Bleeding, Poison, Shock, Chill)",
        "formula": "Ailment_DPS = Hit_Damage × Base% × (1 + Increased_Magnitude) × More_Magnitude × Enemy_Taken",
        "expanded": """
Ailment  | Base% per second | From this damage of the Hit | Deals    | Lasts
---------|------------------|-----------------------------|----------|------
Ignite   | 20%              | Fire                        | Fire     | 5 s
Bleeding | 30%              | Physical                    | Physical | 8 s (5 s on players)
Poison   | 20%              | Physical + Chaos            | Chaos    | 4 s

Hit_Damage  = your damage of those types BEFORE the enemy's mitigation, Critical Damage Bonus included
Enemy_Taken = (1 - Resistance) × (1 + Increased_Damage_Taken), for the type the Ailment deals
Bleeding deals 100% more while the target moves or if it is Aggravated.

Chances from the size of the hit:
  Ignite: 1% per 5% of the target's Ailment Threshold dealt as Fire damage (stacks as Flammability for 8 s)
  Shock:  1% per 4% of the target's Ailment Threshold dealt as Lightning damage, after mitigation
  Chill:  Magnitude = 100% × Cold damage / Ailment Threshold; ignored below 30%, at most 50%
  Bleeding and Poison need their own source of chance; damage gives none
Your own Ailment Threshold is half your maximum Life by default.
""",
        "variables": {
            "Hit_Damage": "The Hit after all of YOUR modifiers (increased, more, crit), before enemy resistances",
            "Increased_Magnitude": "Sum of 'increased Magnitude of Ignite/Poison/Bleeding/Ailments you inflict'",
            "Ailment_Threshold": "The monster's, set by its level (table below)",
        },
        "key_rules": [
            "Damage modifiers scale an Ailment only through the Hit; do not multiply them in a second time",
            "Penetration and Armour Break do not affect Ailment damage",
            "Resistance, Exposure and Shock on the enemy do affect it",
            "Armour does not reduce Bleeding, Ignite or Poison",
            "Bleeding and Poison bypass Energy Shield",
            "Shock makes the target take 20% increased damage",
        ],
        "reference_table": """
Monster level | Ailment Threshold | Fire hit for 100% Ignite | Lightning hit for 100% Shock
--------------|-------------------|--------------------------|-----------------------------
50            | 3,426             | 17,130                   | 13,704
65            | 9,649             | 48,245                   | 38,596
70            | 18,272            | 91,360                   | 73,088
75            | 34,602            | 173,010                  | 138,408
80            | 65,527            | 327,635                  | 262,108
85            | 79,967            | 399,835                  | 319,868
""",
        "example": {
            "scenario": "Hit of 1,000 Fire damage before resistances, 50% increased Magnitude of Ignite, enemy with 40% Fire Resistance, Hits penetrate 30%",
            "calculation": """
Ignite = 1000 × 0.20 × (1 + 0.50) = 300 Fire damage per second
Enemy takes 300 × (1 - 0.40) = 180 per second   (Penetration is not used)
Over 5 seconds: 180 × 5 = 900
""",
            "result": "180 damage per second, 900 in total",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Ignite', 'Flammability', 'Bleeding', 'Poison', 'Shock', 'Chill', 'Ailment Threshold'",
            "Game: gameconstants.datc64 (Ignite 1200, Bleeding 1800, Poison 1200 % per minute; chance multipliers 20 and 25); defaultmonsterstats.datc64 AilmentThreshold",
            "Per PoB: src/Modules/CalcOffence.lua ailment blocks (Shock uses damage after mitigation) — Path of Building Community (MIT, (c) 2016 David Gowor), commit 76a451c47",
        ],
    },
    # =========================================================================
    # DAMAGE OVER TIME
    # =========================================================================
    "dot": {
        "name": "Damage Over Time (Skills)",
        "formula": "DoT_DPS = Base_DoT × (1 + sum(Increased%)) × product(1 + More%) × Enemy_Taken",
        "expanded": """
For skills that deal damage per second directly, such as Essence Drain's debuff or burning ground.
Ignite, Bleeding and Poison work differently: use get_formula 'ailment'.

Enemy_Taken = (1 - Resistance) × (1 + Increased_Damage_Taken)
""",
        "variables": {
            "Base_DoT": "The skill's damage per second at its gem level",
            "Increased%": "'Increased' modifiers that apply: damage over time, the damage type, the skill's own tags",
            "More%": "'More' multipliers, each applied separately",
            "Resistance": "The enemy's resistance, without Penetration",
        },
        "key_rules": [
            "Damage over time does not critically hit",
            "Cast and Attack speed do not change its damage per second",
            "Modifiers to Hit damage do not apply",
            "Penetration does not apply; Exposure and other resistance reductions do",
            "Armour only reduces Hits, so it does nothing against Physical damage over time",
            "Damage over time cannot be converted to another type",
        ],
        "example": {
            "scenario": "100 base damage per second, 200% increased, 50% more, enemy with 25% resistance",
            "calculation": """
100 × (1 + 2.0) × (1 + 0.5) = 450 per second
Enemy takes 450 × (1 - 0.25) = 337.5 per second
""",
            "result": "337.5 damage per second",
        },
        "sources": [
            "Game: keywordpopups.datc64 'Penetration' (Hits only), 'Armour' (Hits only), 'Damage Conversion' (no damage over time)",
        ],
    },
    # =========================================================================
    # BLOCK
    # =========================================================================
    "block": {
        "name": "Block Chance",
        "formula": "Block_Chance = min((Shield_Block + Added_Block) × (1 + Increased_Block/100), Max_Block)",
        "expanded": """
In-game definition (keywordpopups.datc64, 1.0, "Block"): "Blocking completely
prevents the damage of an incoming Hit. You will still take any Stun from the
Blocked hit. You can't Block while Stunned or Frozen. Some Skills used by Bosses
cannot be blocked."

The chance and its limits are per PoB src/Modules/CalcDefence.lua, commit 76a451c47:
Block_Chance = (Shield_Block + Added_Block) × (1 + Increased_Block/100)
Max_Block    = 50% + modifiers to maximum Block chance, never above 90%
""",
        "variables": {
            "Shield_Block": "Block chance of the equipped shield",
            "Added_Block": "Modifiers of the form '+X% to Block chance'",
            "Increased_Block": "Sum of '% increased Block chance' modifiers",
            "Max_Block": "50% by default; raised by '+X% to maximum Block chance', 90% at most",
        },
        "key_rules": [
            "A blocked hit deals no damage, but its Stun still applies",
            "You can't Block while Stunned or Frozen",
            "Boss skills with a red glow cannot be blocked",
            "Default maximum Block chance is 50%, not PoE1's 75%",
            "'Increased' Block chance scales the shield's Block chance; it is not added to it",
            "Glancing Blows no longer affects Block: Evade is Unlucky, Deflect is Lucky (1.0 tree)",
        ],
        "example": {
            "scenario": "25% shield Block chance, 60% increased Block chance",
            "calculation": """
Block = 25% × (1 + 60/100) = 40%
Maximum is 50%, so nothing is lost
""",
            "result": "40% Block chance",
        },
    },
    # =========================================================================
    # CHARGES
    # =========================================================================
    "charges": {
        "name": "Charge Mechanics (Endurance, Frenzy, Power)",
        "formula": "Charges have no inherent bonus; Effect = what the consuming skill or 'per charge' modifier grants",
        "expanded": """
In-game definition (keywordpopups.datc64, 1.0, "Charges"):

  "Charges can be gained from a number of Skills, passives, and other effects.
  They do not grant any inherent benefits, but can be consumed to fuel many
  skills and other effects. Charges last for 15 seconds by default, refreshing
  whenever you gain another charge of the same type. There are three types of
  Charges - Endurance, Frenzy and Power. By default players can have up to 3
  of each type of Charge at once."

There is no per-charge base bonus to multiply. Read the bonus from the skill
that consumes the charges, or from modifiers that say "per Endurance/Frenzy/
Power Charge".
""",
        "variables": {
            "Charges": "Current number of charges of one type",
            "Max_Charges": "Maximum charges (default 3, can be increased)",
            "Duration": "Charge duration (default 15 seconds)",
            "Generation": "How charges are gained (skills, passives, other effects)",
        },
        "key_rules": [
            "No inherent benefit - charges are consumed or counted by modifiers",
            "Charges last 15 seconds by default",
            "Gaining another charge of the same type refreshes the duration",
            "Default maximum 3 of each type",
            "Source: keywordpopups.datc64 (Charges), patch 1.0",
        ],
        "example": {
            "scenario": "A modifier grants 5% increased Attack Speed per Frenzy Charge; you hold 3",
            "calculation": """
Bonus = 3 x 5% = 15% increased Attack Speed (from the modifier, not the charges)
Without that modifier, holding 3 Frenzy Charges grants nothing by itself
""",
            "result": "15% increased Attack Speed from the per-charge modifier",
        },
    },
    # =========================================================================
    # ACCURACY
    # =========================================================================
    "accuracy": {
        "name": "Accuracy and Hit Chance",
        "formula": "Hit_Chance = 1.25 × Accuracy / (Accuracy + 0.3 × Enemy_Evasion)",
        "expanded": """
Players and monsters use different formulas. The game files do not ship them;
both are per PoB src/Modules/CalcDefence.lua, commit 76a451c47.

You attacking a monster (calcs.hitChance):
Hit% = 1.25 × Accuracy / (Accuracy + 0.3 × Monster_Evasion) × 100

A monster attacking you (calcs.monsterHitChance):
Hit%   = (1 - 0.95 × Your_Evasion / (Your_Evasion + 4 × Monster_Accuracy)) × 100
Evade% = 100 - Hit%

Both are limited to 5%-100%.
""",
        "variables": {
            "Accuracy": "The attacker's accuracy rating, after the distance penalty",
            "Enemy_Evasion": "Target's evasion rating",
            "Hit_Chance": "Probability of hitting (5% to 100%)",
        },
        "key_rules": [
            "Hit chance is between 5% and 100%",
            "You always hit once Accuracy is at least 1.2 × the monster's Evasion",
            "Player Attacks lose Accuracy with distance: none within 2 metres, up to 90% less "
            "beyond 9 metres (keywordpopups.datc64, 1.0)",
            "Resolute Technique (1.0 tree): Accuracy Rating is Doubled, Never deal Critical Hits",
            "Accuracy scales with Dexterity",
        ],
        "example": {
            "scenario": "You: 1000 accuracy vs 1000 evasion. Monster: 1000 accuracy vs your 1000 evasion",
            "calculation": """
You hit:     1.25 × 1000 / (1000 + 0.3 × 1000) = 1250 / 1300 = 96%
Monster hits: 1 - 0.95 × 1000 / (1000 + 4 × 1000) = 1 - 0.19 = 81%
""",
            "result": "96% chance to hit; 19% chance to evade",
        },
    },
}


# Other words for the same formula: the game's own spelling and what players call things.
FORMULA_ALIASES: Dict[str, str] = {
    "armour": "armor",
    "physical damage reduction": "armor",
    "damage": "dps",
    "effective hp": "ehp",
    "effective hit pool": "ehp",
    "max hit": "ehp",
    "maximum hit": "ehp",
    "res": "resistance",
    "reservation": "spirit",
    "poise": "stun",
    "critical": "crit",
    "inevitable": "crit",
    "lucky": "crit",
    "bifurcated": "crit",
    "exposure": "penetration",
    "aoe": "area",
    "radius": "area",
    "convert": "conversion",
    "converted": "conversion",
    "gain as extra": "conversion",
    "gained as extra": "conversion",
    "added as extra": "conversion",
    "damage over time": "dot",
    "ignite": "ailment",
    "flammability": "ailment",
    "bleed": "ailment",
    "bleeding": "ailment",
    "poison": "ailment",
    "shock": "ailment",
    "chill": "ailment",
    "evasion": "accuracy",
    "evade": "accuracy",
    "hit chance": "accuracy",
    "chance to hit": "accuracy",
    "endurance": "charges",
    "frenzy": "charges",
    "power charge": "charges",
    "charge": "charges",
}


def _find_formula_key(text: str) -> Optional[str]:
    """Match a formula by name or alias, on whole words ('heavy stun', 'Resistances').

    The longest name wins, so 'damage over time' is not read as 'damage'.
    """
    words = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    names = {**{key: key for key in FORMULAS}, **FORMULA_ALIASES}
    if words in names:
        return names[words]
    for name in sorted(names, key=len, reverse=True):
        if re.search(rf"\b{name}s?\b", words):
            return names[name]
    return None


def get_formula(formula_type: str) -> Dict[str, Any]:
    """
    Get a specific formula by type.

    Args:
        formula_type: The formula identifier (e.g., 'dps', 'ehp', 'armor')

    Returns:
        Formula data dict or {'error': 'message'} if not found
    """
    key = _find_formula_key(formula_type or "")
    if key:
        return FORMULAS[key]
    return {"error": f"Formula '{formula_type}' not found"}


def get_all_formula_names() -> List[str]:
    """Get list of all available formula types."""
    return list(FORMULAS.keys())


def get_formulas_by_category(category: str) -> Dict[str, Dict[str, Any]]:
    """
    Get all formulas in a category.

    Categories: damage, defense, resources, utility
    """
    category_map = {
        "damage": ["dps", "crit", "penetration", "area", "conversion", "ailment", "dot"],
        "defense": ["ehp", "armor", "resistance", "block", "evasion"],
        "resources": ["leech", "spirit", "charges"],
        "utility": ["stun", "accuracy"],
    }

    category = category.lower().strip()
    if category not in category_map:
        return {}

    return {key: FORMULAS[key] for key in category_map[category] if key in FORMULAS}
