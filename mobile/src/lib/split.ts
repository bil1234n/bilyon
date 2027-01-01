/** How a bill is shared: the same sums as the server (backend/apps/split/bills.py), so the screen never surprises anyone. */

/** `null` in `fixed` means "an equal part of whatever is left". Returns null while the shares don't add up. */
export function shareOut(total: number, fixed: (number | null)[], includeMe: boolean): {amounts: number[]; mine: number} | null {
  const rest = total - fixed.reduce<number>((a, x) => a + (x ?? 0), 0);
  const equal = fixed.filter(x => x === null).length;
  const parts = equal + (includeMe ? 1 : 0);
  if (rest < 0 || (parts > 0 && rest < parts) || fixed.some(x => x !== null && x <= 0) || (!parts && rest > 0)) {
    return null;
  }
  const each = parts ? Math.floor(rest / parts) : 0;
  let extra = parts ? rest % parts : 0;
  const amounts = fixed.map(x => {
    if (x !== null) {
      return x;
    }
    const more = !includeMe && extra > 0 ? 1 : 0; // santims that don't divide: mine, or the first people's
    extra -= more;
    return each + more;
  });
  return {amounts, mine: total - amounts.reduce((a, b) => a + b, 0)};
}
