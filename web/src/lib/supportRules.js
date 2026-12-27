/**
 * Which supports fit a skill, by the game's own rules.
 *
 * Same rules as src/optimizer/support_validation.py (the MCP tool
 * validate_support_combination), which follows Path of Building's
 * src/Modules/CalcTools.lua and CalcActiveSkill.lua (commit 76a451c47, MIT).
 * Data: scripts/build_web_skill_supports_v1.py.
 */

/** Evaluate a list of skill types with AND, OR and NOT after their operands. */
function matches(expression, types) {
  const stack = [];
  for (const token of expression) {
    if (token === 'AND' || token === 'OR') {
      if (stack.length < 2) continue;
      const right = stack.pop();
      const left = stack.pop();
      stack.push(token === 'AND' ? left && right : left || right);
    } else if (token === 'NOT') {
      if (stack.length) stack.push(!stack.pop());
    } else {
      stack.push(types.has(token));
    }
  }
  return stack.includes(true);
}

function applies(support, types, minionTypes) {
  if (support.exclude && matches(support.exclude, types)) return false;
  if (!support.require || matches(support.require, types)) return true;
  if (support.ignoreMinion) return false;
  return matches(support.require, new Set([...types, ...minionTypes]));
}

/** Ids of the supports that work on one effect. A support can add types that let others in. */
function supportsOnEffect(effect, supports) {
  const fitting = new Set();
  if (effect.unsupportable) return fitting;
  const types = new Set(effect.types);
  let changed = true;
  while (changed) {
    changed = false;
    for (const support of supports) {
      if (fitting.has(support.id) || !applies(support, types, effect.minion || [])) continue;
      fitting.add(support.id);
      for (const type of support.add || []) types.add(type);
      changed = true;
    }
  }
  return fitting;
}

/**
 * Ids of the supports in a setup that work on the skill, or on another skill that
 * the gems of the setup grant.
 * @param {Object} skill
 * @param {Object[]} supports
 * @returns {Set<string>}
 */
export function fittingSupports(skill, supports) {
  const effects = new Map();
  for (const effect of [skill, ...supports].flatMap((gem) => gem.effects || [])) {
    if (!effects.has(effect.id)) effects.set(effect.id, effect);
  }
  return new Set([...effects.values()].flatMap((e) => [...supportsOnEffect(e, supports)]));
}

/** Whether a skill can hold only one of these two supports: they share a gem family. */
export function sameFamily(a, b) {
  return (a.family || []).some((family) => (b.family || []).includes(family));
}
