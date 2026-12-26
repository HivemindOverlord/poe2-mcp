"""
PoE2 Calculation Formulas

This module provides calculation formulas for Claude to use when analyzing builds.
MCP provides the formulas; Claude performs the calculations.

VERIFIED FOR POE2 - January 2026
"""

from typing import Any, Dict, List, Optional

# =============================================================================
# FORMULA DEFINITIONS
# =============================================================================

FORMULAS: Dict[str, Dict[str, Any]] = {
    # =========================================================================
    # DPS CALCULATIONS
    # =========================================================================
    "dps": {
        "name": "Damage Per Second (DPS)",
        "formula": "DPS = Base_Damage × (1 + sum(Increased%)) × product(1 + More%) × Attack_Speed × Crit_Multi_Factor",
        "expanded": """
DPS = Base × Increased × More × Speed × Crit

Where:
- Increased = (1 + sum of all "increased" modifiers)
- More = (1 + more1) × (1 + more2) × ... (each "more" multiplies separately)
- Crit_Multi_Factor = 1 + (Crit_Chance × (Crit_Multi - 1))
""",
        "variables": {
            "Base_Damage": "Weapon damage or spell base damage (from gem level)",
            "Increased%": "All 'increased' modifiers are ADDITIVE with each other",
            "More%": "Each 'more' modifier is MULTIPLICATIVE (applied separately)",
            "Attack_Speed": "Attacks per second (or cast speed for spells)",
            "Crit_Chance": "Chance to critically strike (0.0 to 1.0, capped at 1.0)",
            "Crit_Multi": "1 + Critical Damage Bonus (default bonus +100%, so 2.0×)",
        },
        "calculation_order": [
            "1. Calculate base damage (weapon + flat added damage)",
            "2. Sum ALL 'increased' modifiers (additive)",
            "3. Apply increased: Base × (1 + increased_sum)",
            "4. Apply each 'more' multiplier separately (multiplicative)",
            "5. Apply attack/cast speed",
            "6. Apply effective crit multiplier",
        ],
        "key_rules": [
            "'Increased' modifiers ADD together, then multiply once",
            "'More' modifiers each MULTIPLY separately",
            "100% increased + 50% increased = 150% increased (one 2.5× multiplier)",
            "50% more + 30% more = 1.5 × 1.3 = 1.95× (two separate multipliers)",
            "Crit chance is capped at 100%",
        ],
        "example": {
            "scenario": "Skill with 100 base damage, 200% increased, 50% more, 30% more, 2.0 APS, 50% crit, 200% multi",
            "calculation": """
Base: 100
Increased: 100 × (1 + 2.0) = 300
More #1: 300 × 1.5 = 450
More #2: 450 × 1.3 = 585
Speed: 585 × 2.0 = 1170
Crit Factor: 1 + (0.5 × (2.0 - 1)) = 1.5
Final: 1170 × 1.5 = 1755 DPS
""",
            "result": "1,755 DPS",
        },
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
            "Armor is MORE effective against small hits",
            "Armor is LESS effective against big hits",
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
Effective Resistance = min(Base_Res + Bonus_Res, Max_Res) - Penetration

Where:
- Base_Res = sum of all resistance sources
- Max_Res = 75% default, can be increased to 90% cap
- Penetration = enemy penetration (reduces YOUR resistance)
""",
        "variables": {
            "Resistance": "Total elemental resistance percentage",
            "Max_Resistance": "Maximum resistance (75% default, 90% hard cap)",
            "Penetration": "Enemy resistance penetration",
            "Exposure": "Debuff that reduces resistance (stacks additively)",
        },
        "key_rules": [
            "Default cap is 75%",
            "Hard cap is 90% (cannot exceed)",
            "Negative resistance means taking MORE damage",
            "Elemental resistances carry an area-level penalty: -10% from area level 16, "
            "-20% from 33, -30% from 45, -40% from 54, -50% from 60, -60% from 65 (maps) "
            "(resistancepenaltyperarealevel.datc64)",
            "-60% chaos resistance = 160% chaos damage taken",
            "Penetration applies AFTER your resistance calculation",
            "Each 1% max res above cap is very valuable",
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
        "name": "Life Leech",
        "formula": "Leech_Per_Hit = Damage_Dealt × Leech_Rate%",
        "expanded": """
Leech Recovery Rate:
- Each leech instance heals over time
- Default: 2% of max life per second PER INSTANCE
- Total leech rate capped at 20% of max life per second

Overleech:
- Normally, leech stops when you reach full life
- Overleech allows leech to continue past full life
- Creates a 'buffer' of incoming healing
""",
        "variables": {
            "Damage_Dealt": "Damage dealt by the hit (after all calculations)",
            "Leech_Rate": "Percentage of damage leeched (e.g., 5% = 0.05)",
            "Instance_Rate": "How fast each leech instance heals (default 2%/sec of max life)",
            "Max_Leech_Rate": "Maximum total leech per second (default 20% of max life)",
            "Overleech": "Whether leech continues past full life",
        },
        "calculation_order": [
            "1. Calculate damage dealt by hit",
            "2. Apply leech rate: Leech_Amount = Damage × Leech%",
            "3. Create leech instance (heals over time)",
            "4. Sum all active leech instances",
            "5. Cap at max leech rate (20% of max life/sec default)",
            "6. If overleech: continue healing past full life",
        ],
        "key_rules": [
            "Leech is based on DAMAGE DEALT, not damage before mitigation",
            "Default instance rate: 2% of max life per second",
            "Default max rate cap: 20% of max life per second",
            "Without overleech, leech stops at full life",
            "Overleech creates healing buffer above max life",
            "Physical damage leech is most common (some items/gems)",
            "Elemental damage leech requires specific sources",
        ],
        "reference_table": """
Max Life | 20% Leech Cap/sec | Time to Full (from 0%)
---------|-------------------|------------------------
1,000    | 200/sec           | 5.0 seconds
2,000    | 400/sec           | 5.0 seconds
3,000    | 600/sec           | 5.0 seconds
5,000    | 1,000/sec         | 5.0 seconds

Note: With enough damage and leech %, you'll always hit the cap.
More leech % doesn't help once capped - need faster leech rate.
""",
        "example": {
            "scenario": "5% physical leech, 2000 damage hit, 3000 max life",
            "calculation": """
Leech amount = 2000 × 0.05 = 100 life
Instance rate = 3000 × 0.02 = 60 life/sec
Instance duration = 100 / 60 = 1.67 seconds

If hitting rapidly, instances stack:
5 hits = 5 instances = 300 life/sec
But capped at 20%: 3000 × 0.20 = 600 life/sec max
""",
            "result": "100 life per hit, capped at 600 life/sec recovery",
        },
    },
    # =========================================================================
    # SPIRIT
    # =========================================================================
    "spirit": {
        "name": "Spirit Resource",
        "formula": "Available_Spirit = Base_Spirit + Gear_Spirit + Passive_Spirit - Reserved_Spirit",
        "expanded": """
Spirit is a PoE2-specific resource that limits how many persistent skills you can run.

Skills that reserve Spirit:
- Auras (Herald of Ash, etc.)
- Minions (Wolf Pack, etc.)
- Some buff skills

Spirit Sources:
- Gear (weapons, amulets, body armor can roll Spirit)
- Passive tree nodes
- Base spirit from level/class
""",
        "variables": {
            "Base_Spirit": "Spirit from level/class",
            "Gear_Spirit": "Spirit from equipped items",
            "Passive_Spirit": "Spirit from passive tree",
            "Reserved_Spirit": "Spirit used by active auras/minions",
        },
        "key_rules": [
            "Spirit is a HARD LIMIT - can't reserve more than you have",
            "Different from mana reservation (which is percentage-based)",
            "Minions and auras compete for the same Spirit pool",
            "Higher level gems often cost more Spirit",
            "Spirit appears on weapons, amulets, body armor, focus items",
        ],
        "example": {
            "scenario": "100 base spirit, +50 from gear, Herald (30) + Wolf Pack (45)",
            "calculation": """
Total Spirit = 100 + 50 = 150
Reserved = 30 + 45 = 75
Remaining = 150 - 75 = 75 Spirit available
""",
            "result": "75 Spirit remaining for additional skills",
        },
    },
    # =========================================================================
    # STUN
    # =========================================================================
    "stun": {
        "name": "Stun Mechanics",
        "formula": "Stun_Chance = Damage / (Damage + Stun_Threshold)",
        "expanded": """
Stun Threshold = Max_Life × (1 + Stun_Threshold_Increases)

Stun occurs when:
- Hit damage exceeds stun threshold check
- Random roll based on damage vs threshold
""",
        "variables": {
            "Damage": "Hit damage BEFORE mitigation",
            "Stun_Threshold": "Target's stun threshold (based on max life)",
            "Max_Life": "Target's maximum life",
            "Stun_Duration": "How long the stun lasts",
        },
        "key_rules": [
            "Stun is checked BEFORE damage mitigation",
            "Higher life = harder to stun",
            "Stun threshold increases make you harder to stun",
            "Stun avoidance/immunity exists on gear and passives",
            "Bosses often have stun immunity phases",
        ],
        "example": {
            "scenario": "500 damage hit vs target with 1000 stun threshold",
            "calculation": """
Stun Chance = 500 / (500 + 1000)
            = 500 / 1500
            = 0.33 (33%)
""",
            "result": "33% chance to stun",
        },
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
        "name": "Damage Conversion",
        "formula": "Converted = Base_Damage × Conversion%",
        "expanded": """
Conversion order (hardcoded):
Physical → Lightning → Cold → Fire → Chaos

Rules:
- Conversion happens BEFORE 'increased' modifiers
- Converted damage benefits from BOTH original and new type modifiers
- Over 100% conversion is normalized
- 'Added as' is separate from conversion
""",
        "variables": {
            "Base_Damage": "Original damage before conversion",
            "Conversion%": "Percentage converted to new type",
            "Added_As": "Extra damage added as another type (not conversion)",
        },
        "key_rules": [
            "Conversion is one-way only (follows the chain)",
            "Physical → Lightning → Cold → Fire → Chaos",
            "Cannot convert backwards (Fire cannot become Cold)",
            "Converted damage gains bonuses from BOTH types",
            "'Added as X' is NOT conversion - it's extra damage",
            "Over 100% conversion normalizes proportionally",
        ],
        "example": {
            "scenario": "100 physical, 50% converted to cold, +50% phys, +100% cold",
            "calculation": """
Base: 100 physical
After conversion: 50 physical, 50 cold

Physical portion: 50 × (1 + 0.5) = 75
Cold portion: 50 × (1 + 0.5 + 1.0) = 125
(Cold gets BOTH phys and cold bonuses)

Total: 75 + 125 = 200 damage
""",
            "result": "200 total damage (75 phys + 125 cold)",
        },
    },
    # =========================================================================
    # DAMAGE OVER TIME
    # =========================================================================
    "dot": {
        "name": "Damage Over Time (DoT)",
        "formula": "DoT_DPS = Base_DoT × (1 + Increased_DoT%) × (1 + More_DoT%)",
        "expanded": """
DoT does NOT crit (unless specifically stated)
DoT does NOT benefit from attack/cast speed
DoT has its own 'increased' and 'more' modifiers
""",
        "variables": {
            "Base_DoT": "Base damage per second of the DoT",
            "Duration": "How long the DoT lasts",
            "Increased_DoT": "Sum of increased DoT damage modifiers",
            "More_DoT": "More DoT damage multipliers",
        },
        "key_rules": [
            "DoT cannot crit by default",
            "DoT damage is separate from hit damage",
            "DoT ignores armor (physical DoT still does physical damage type)",
            "DoT benefits from 'damage over time' modifiers",
            "Ailment DoTs (ignite, poison, bleed) scale differently",
            "Poison/Ignite/Bleed have their own specific formulas",
        ],
        "example": {
            "scenario": "100 base DoT, 200% increased DoT, 50% more DoT",
            "calculation": """
DoT = 100 × (1 + 2.0) × (1 + 0.5)
    = 100 × 3.0 × 1.5
    = 450 DPS
""",
            "result": "450 DoT DPS",
        },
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


def get_formula(formula_type: str) -> Dict[str, Any]:
    """
    Get a specific formula by type.

    Args:
        formula_type: The formula identifier (e.g., 'dps', 'ehp', 'armor')

    Returns:
        Formula data dict or {'error': 'message'} if not found
    """
    formula_type = formula_type.lower().strip()

    if formula_type in FORMULAS:
        return FORMULAS[formula_type]

    # Try fuzzy matching
    for key in FORMULAS:
        if formula_type in key or key in formula_type:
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
        "damage": ["dps", "crit", "penetration", "area", "conversion", "dot"],
        "defense": ["ehp", "armor", "resistance", "block", "evasion"],
        "resources": ["leech", "spirit", "charges"],
        "utility": ["stun", "accuracy"],
    }

    category = category.lower().strip()
    if category not in category_map:
        return {}

    return {key: FORMULAS[key] for key in category_map[category] if key in FORMULAS}
