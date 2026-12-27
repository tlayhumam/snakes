type BadgeTarget = {
  x: number;
  aboveY: number;
  belowY: number;
  minY: number;
  maxY: number;
  now: number;
};

/** Keep the cash-out badge clear of the HUD without jumping between sides. */
export class ArenaBadgePlacement {
  private below: boolean | null = null;
  private lastY: number | null = null;
  private offsetY = 0;
  private switchedAt = -Infinity;
  private result = { x: 0, y: 0 };

  place({ x, aboveY, belowY, minY, maxY, now }: BadgeTarget): { x: number; y: number } {
    const previous = this.below;
    if (previous === null) this.below = aboveY < minY;
    else if (previous && aboveY >= minY + 10) this.below = false;
    else if (!previous && aboveY < minY - 10) this.below = true;

    const targetY = Math.max(minY, Math.min(maxY, this.below ? belowY : aboveY));
    if (previous !== null && previous !== this.below && this.lastY !== null) {
      this.offsetY = this.lastY - targetY;
      this.switchedAt = now;
    }
    const remaining = Math.max(0, 1 - Math.max(0, now - this.switchedAt) / 100);
    // Only a side switch eases. Ordinary motion, including X, follows instantly.
    this.result.x = x;
    this.result.y = Math.max(minY, Math.min(maxY, targetY + this.offsetY * remaining * remaining));
    this.lastY = this.result.y;
    return this.result;
  }
}
