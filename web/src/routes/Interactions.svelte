<!-- svelte.config.js turns runes off for the site; without them this page does not load -->
<svelte:options runes={true} />

<script>
  import { onMount } from 'svelte';
  import { fittingSupports, sameFamily } from '../lib/supportRules.js';

  // Pick a skill, see the supports that work on it by the game's own rules,
  // build a setup and see at once what is wrong with it.

  const MAX_SUPPORTS = 5; // support sockets of a fully socketed skill gem
  const MAX_SHOWN = 60;

  let data = $state.raw(null);
  let error = $state(null);
  let query = $state('');
  let selectedSkill = $state.raw(null);
  let chosen = $state.raw([]);      // chosen supports
  let supportFilter = $state('');

  onMount(async () => {
    try {
      const r = await fetch('./data/skill_support_interactions.json');
      if (!r.ok) throw new Error('Failed to load interaction data');
      data = await r.json();
    } catch (e) {
      error = e.message;
    }
  });

  const matchingSkills = $derived.by(() => {
    if (!data) return [];
    const q = query.trim().toLowerCase();
    return data.skills.filter(s => s.name.toLowerCase().includes(q));
  });

  // Supports that work next to the chosen ones. A chosen support can let others in.
  const compatibleSupports = $derived.by(() => {
    if (!data || !selectedSkill) return [];
    return data.supports.filter(s =>
      chosen.includes(s) || fittingSupports(selectedSkill, [...chosen, s]).has(s.id));
  });
  const shownSupports = $derived.by(() => {
    const f = supportFilter.trim().toLowerCase();
    return compatibleSupports.filter(s => s.name.toLowerCase().includes(f));
  });

  const problems = $derived.by(() => {
    if (!selectedSkill) return [];
    const out = [];
    chosen.forEach((a, i) => {
      for (const b of chosen.slice(i + 1)) {
        if (sameFamily(a, b)) out.push(`${a.name} + ${b.name}: a skill can hold only one of them`);
      }
    });
    const fitting = fittingSupports(selectedSkill, chosen);
    for (const s of chosen) {
      if (!fitting.has(s.id)) out.push(`${s.name} does not work on ${selectedSkill.name}`);
    }
    if (chosen.length > MAX_SUPPORTS) {
      out.push(`${chosen.length} supports: a skill gem has at most ${MAX_SUPPORTS} support sockets`);
    }
    return out;
  });

  function pickSkill(s) {
    selectedSkill = s;
    chosen = [];
    supportFilter = '';
  }
  function toggleSupport(support) {
    chosen = chosen.includes(support)
      ? chosen.filter(s => s !== support)
      : [...chosen, support];
  }
  function conflictsWith(support) {
    return chosen.some(c => c !== support && sameFamily(c, support));
  }
</script>

{#snippet skillType(skill)}
  <span class="cat {skill.type.toLowerCase()}">{skill.type}</span>
{/snippet}

<div class="explorer">
  <h1>Skill &amp; Support Interaction Explorer</h1>
  <p class="sub">
    Pick a skill to see every support that works on it, build a setup, and see
    problems at once. Taken from the game files
    ({data ? `${data.skills.length} skills, ${data.supports.length} supports` : '…'}).
  </p>

  {#if error}
    <div class="error">Error: {error}</div>
  {:else if !data}
    <div class="loading">Loading interaction data…</div>
  {:else}
    <div class="grid">
      <!-- left: skill picker -->
      <div class="panel">
        <h2>1. Pick a skill</h2>
        <input class="search" placeholder="Search skills…" bind:value={query} />
        <ul class="list">
          {#each matchingSkills.slice(0, MAX_SHOWN) as s (s.name)}
            <li>
              <button
                class:selected={selectedSkill === s}
                onclick={() => pickSkill(s)}>
                <span class="name">{s.name}</span>
                {@render skillType(s)}
              </button>
            </li>
          {/each}
          {#if matchingSkills.length === 0}
            <li class="empty">No skills match “{query}”.</li>
          {:else if matchingSkills.length > MAX_SHOWN}
            <li class="empty">{matchingSkills.length - MAX_SHOWN} more. Search to find them.</li>
          {/if}
        </ul>
      </div>

      <!-- middle: compatible supports -->
      <div class="panel">
        <h2>2. Compatible supports</h2>
        {#if !selectedSkill}
          <p class="hint">Select a skill on the left.</p>
        {:else}
          <p class="ctx">
            <strong>{selectedSkill.name}</strong>
            {@render skillType(selectedSkill)}
            — {compatibleSupports.length} compatible supports
            {#if selectedSkill.granted}<br />Comes from an item or the passive tree, not from a skill gem.{/if}
          </p>
          <input class="search" placeholder="Filter supports…" bind:value={supportFilter} />
          <ul class="list supports">
            {#each shownSupports as s (s.id)}
              <li>
                <button
                  class:chosen={chosen.includes(s)}
                  class:conflict={conflictsWith(s)}
                  onclick={() => toggleSupport(s)}>
                  {s.name}
                  {#if conflictsWith(s)}<span class="warn">conflict</span>{/if}
                </button>
              </li>
            {/each}
            {#if shownSupports.length === 0}
              <li class="empty">No support that works on this skill matches.</li>
            {/if}
          </ul>
        {/if}
      </div>

      <!-- right: your setup -->
      <div class="panel">
        <h2>3. Your setup</h2>
        {#if chosen.length === 0}
          <p class="hint">Click supports to add them.</p>
        {:else}
          <ul class="chosen-list">
            {#each chosen as c (c.id)}
              <li>
                <span>{c.name}</span>
                <button class="x" aria-label="Remove {c.name}" onclick={() => toggleSupport(c)}>×</button>
              </li>
            {/each}
          </ul>
          {#if problems.length > 0}
            <div class="conflicts">
              <h3>⚠ Problems</h3>
              <ul>
                {#each problems as problem}
                  <li>{problem}</li>
                {/each}
              </ul>
            </div>
          {:else}
            <div class="ok">✓ These supports work together on {selectedSkill.name}</div>
          {/if}
        {/if}
      </div>
    </div>

    <p class="note">
      A support can be allowed on a skill and still do nothing for it, such as
      more fire damage on a skill that deals none. This page does not check that,
      nor attributes and Spirit.
    </p>
  {/if}
</div>

<style>
  .explorer { max-width: 1300px; margin: 0 auto; }
  h1 { color: var(--accent); margin-bottom: 0.25rem; }
  .sub { color: var(--text-secondary); margin-bottom: 1.5rem; }
  .grid { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 1rem; }
  .panel {
    background: var(--bg-secondary);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    min-height: 300px;
  }
  .panel h2 { font-size: 1.1rem; color: var(--text-primary); margin-top: 0; }
  .search {
    width: 100%; padding: 0.5rem; margin-bottom: 0.75rem;
    background: var(--bg-primary); border: 1px solid var(--border);
    border-radius: 4px; color: var(--text-primary); box-sizing: border-box;
  }
  .list { list-style: none; padding: 0; margin: 0; max-height: 460px; overflow-y: auto; }
  .list button {
    width: 100%; text-align: left; padding: 0.45rem 0.6rem; margin-bottom: 2px;
    background: var(--bg-primary); border: 1px solid transparent;
    border-radius: 4px; color: var(--text-primary); cursor: pointer;
    display: flex; justify-content: space-between; align-items: center; gap: 0.5rem;
  }
  .list button:hover { border-color: var(--accent); }
  .list button.selected { background: rgba(175,96,37,0.25); border-color: var(--accent); }
  .list button.chosen { background: rgba(40,120,60,0.3); border-color: #3a8; }
  .list button.conflict { border-color: #dc3545; }
  .cat { font-size: 0.7rem; padding: 0.1rem 0.4rem; border-radius: 3px; text-transform: uppercase; }
  .cat { background: rgba(130,130,150,0.25); color: var(--text-secondary); white-space: nowrap; }
  .cat.spell { background: rgba(80,130,220,0.3); color: #9bf; }
  .cat.attack { background: rgba(200,120,40,0.3); color: #fc9; }
  .warn { font-size: 0.7rem; color: #f88; margin-left: 0.4rem; }
  .ctx { color: var(--text-secondary); margin-bottom: 0.5rem; }
  .hint, .empty { color: var(--text-secondary); font-style: italic; }
  .chosen-list { list-style: none; padding: 0; margin: 0; }
  .chosen-list li {
    display: flex; justify-content: space-between; align-items: center;
    padding: 0.4rem 0.6rem; background: var(--bg-primary);
    border-radius: 4px; margin-bottom: 3px;
  }
  .x { background: none; border: none; color: #f88; cursor: pointer; font-size: 1.1rem; }
  .conflicts { margin-top: 1rem; background: rgba(220,53,69,0.12);
    border: 1px solid rgba(220,53,69,0.4); border-radius: 6px; padding: 0.75rem; }
  .conflicts h3 { margin: 0 0 0.4rem; color: #f66; font-size: 0.95rem; }
  .conflicts ul { margin: 0; padding-left: 1.2rem; }
  .ok { margin-top: 1rem; color: #5c9; }
  .note { margin-top: 1.5rem; color: var(--text-secondary); font-size: 0.85rem; }
  .note code { background: var(--bg-secondary); padding: 0.1rem 0.3rem; border-radius: 3px; }
  .error { background: rgba(220,53,69,0.1); border: 1px solid rgba(220,53,69,0.3);
    padding: 1rem; border-radius: 6px; color: #f66; }
  @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
</style>
