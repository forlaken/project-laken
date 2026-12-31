/**
 * Each module has its own prompt line ("E: ride the lift"); one is shown. The module in control (game.mode)
 * wins, else the one that changed most recently, so modules that set or clear theirs every frame can't erase
 * each other's.
 */
export class Prompts {
  private lines = new Map<string, { text: string; since: number }>();
  private clock = 0;

  set(module: string, text: string | null) {
    if (!text) this.lines.delete(module);
    else if (this.lines.get(module)?.text !== text) this.lines.set(module, { text, since: ++this.clock });
  }

  /** The line to show while `owner` (the module named by game.mode, or core when walking) is in control. */
  shown(owner: string): string | null {
    const own = this.lines.get(owner);
    if (own) return own.text;
    let newest: { text: string; since: number } | undefined;
    for (const line of this.lines.values()) if (!newest || line.since > newest.since) newest = line;
    return newest?.text ?? null;
  }
}
