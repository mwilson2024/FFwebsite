/* Pure draft state. MFL review and submission remain server-authoritative. */
((root, factory) => {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.LineupStudioState = api;
})(typeof window === 'object' ? window : globalThis, () => {
  const normalize = value => { const position = String(value || '').toUpperCase(); return ({'D/ST':'DEF', DST:'DEF', K:'PK'}[position] || position); };
  class Draft {
    constructor(players, specs, rules = [], savedVisible = true) {
      this.players = new Map(players.map(p => [p.id, {...p, position:normalize(p.position)}]));
      this.specs = specs.map(s => ({...s, positions:s.positions.map(normalize)}));
      this.rules = rules.map(r => ({...r, positions:r.positions.map(normalize)}));
      this.initial = new Set(players.filter(p => p.current).map(p => p.id));
      this.selected = new Set(this.initial);
      this.savedVisible = savedVisible;
      this.assignment = this.solve(this.selected) || new Map();
    }
    eligible(id, index) { return this.players.has(id) && Boolean(this.specs[index]?.positions.includes(this.players.get(id).position)); }
    protectedMembership(ids) {
      return [...this.players.values()].every(p => !p.fixed || ids.has(p.id) === this.initial.has(p.id));
    }
    withinLimits(ids, full = ids.size === this.specs.length) {
      return this.rules.every(rule => {
        const count = [...ids].filter(id => rule.positions.includes(this.players.get(id)?.position)).length;
        return count <= rule.maximum && (!full || count >= rule.minimum);
      });
    }
    slotLabel(index) {
      const slot = this.specs[index], player = this.players.get(this.assignment.get(index));
      return slot?.preferred_position && player && player.position !== slot.preferred_position ? player.position : slot?.label;
    }
    choice(index, id) {
      const position = this.players.get(id)?.position, label = normalize(this.slotLabel(index));
      if (['QB','DEF','PK','TE'].includes(label) && position !== label) return null;
      if (['RB','WR','FLEX'].includes(label) && !['RB','WR','TE'].includes(position)) return null;
      return this.preview(index, id);
    }
    benchTarget(index, id) {
      const next = this.choice(index, id);
      // A flexible solve can succeed by filling an entirely different empty
      // slot. Only offer a drop if it actually fills the indicated opening.
      return next?.assignment.has(index) ? next : null;
    }
    startOptions(id) {
      const swaps = [];
      for (let index = 0; index < this.specs.length; index++) {
        if (!this.benchTarget(index, id)) continue;
        if (!this.assignment.has(index)) return {open:index, swaps:[]};
        swaps.push(index);
      }
      return {open:null, swaps};
    }
    solve(ids, forcedId = null, forcedIndex = null, prefer = true) {
      if (ids.size > this.specs.length || [...ids].some(id => !this.players.has(id))) return null;
      const result = new Map();
      if (forcedId !== null) {
        if (!this.eligible(forcedId, forcedIndex)) return null;
        result.set(forcedIndex, forcedId);
      }
      const order = this.specs.map((_, i) => i).sort((a,b) => this.specs[a].positions.length - this.specs[b].positions.length || a-b);
      const place = (id, seen) => {
        const previous = [...(this.assignment || [])].find(([, value]) => value === id)?.[0];
        const preferred = previous === undefined ? order : [previous, ...order.filter(i => i !== previous)];
        for (const index of preferred) {
          if (index === forcedIndex || seen.has(index) || !this.eligible(id, index)) continue;
          if (prefer && this.specs[index].preferred_position && this.specs[index].preferred_position !== this.players.get(id).position) continue;
          seen.add(index);
          if (!result.has(index) || place(result.get(index), seen)) { result.set(index, id); return true; }
        }
        return false;
      };
      for (const id of [...ids].sort()) if (id !== forcedId && !place(id, new Set())) return prefer ? this.solve(ids, forcedId, forcedIndex, false) : null;
      return result;
    }
    get lockUnknown() { return !this.savedVisible && [...this.players.values()].some(p => p.locked); }
    get valid() { return !this.lockUnknown && this.selected.size === this.specs.length && this.assignment.size === this.selected.size && this.protectedMembership(this.selected) && this.withinLimits(this.selected); }
    get changes() { return Math.max([...this.selected].filter(id => !this.initial.has(id)).length, [...this.initial].filter(id => !this.selected.has(id)).length); }
    total(ids = this.selected) {
      const values = [...ids].map(id => this.players.get(id)?.projection);
      return values.every(v => typeof v === 'number' && Number.isFinite(v)) ? values.reduce((a,b) => a+b, 0) : null;
    }
    preview(index, id) {
      const player = this.players.get(id), previous = this.assignment.get(index);
      if (this.lockUnknown || !this.specs[index] || !player || player.fixed || this.selected.has(id) || (previous && this.players.get(previous).fixed)) return null;
      const next = new Set(this.selected);
      if (previous) next.delete(previous);
      next.add(id);
      if (!this.protectedMembership(next) || !this.withinLimits(next)) return null;
      // A WR can replace an RB through FLEX reassignment while retaining every
      // other starter. Slot labels do not change MFL's starter/bench membership.
      const preferred = this.specs[index].preferred_position;
      const assignment = (this.eligible(id, index) && (!preferred || preferred === player.position) ? this.solve(next, id, index) : null) || this.solve(next);
      return assignment ? {selected:next, assignment, previous, added:id} : null;
    }
    replace(index, id) {
      const next = this.preview(index, id);
      if (!next) return false;
      this.selected = next.selected; this.assignment = next.assignment;
      return true;
    }
    bench(id) {
      if (this.lockUnknown || !this.selected.has(id) || this.players.get(id)?.fixed) return false;
      const next = new Set(this.selected); next.delete(id);
      const assignment = this.solve(next);
      if (!assignment) return false;
      this.selected = next; this.assignment = assignment; return true;
    }
    apply(ids) {
      const next = new Set(ids);
      if (this.lockUnknown || !this.protectedMembership(next) || !this.withinLimits(next)) return false;
      const assignment = this.solve(next);
      if (!assignment) return false;
      this.selected = next; this.assignment = assignment; return true;
    }
    reset() { this.selected = new Set(this.initial); this.assignment = this.solve(this.selected) || new Map(); }
  }
  return {Draft, normalize};
});
