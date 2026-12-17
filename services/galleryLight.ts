import type { DuyguFiltresi, DuyguKodu } from '../constants/duyguSunumu';

type Write = (command: DuyguKodu | 'off') => Promise<boolean>;

// One process-wide LED owner. Native GATT serializes writes, including a
// priority command that arrives while a gallery write is awaiting its ACK.
export class GalleryLight {
  private session?: symbol;
  private write?: Write;
  private filter: DuyguFiltresi = 'tumu';
  private active = false;
  private connected = false;
  private lit?: DuyguKodu;
  private timer?: ReturnType<typeof setTimeout>;
  private pending = false;
  private revision = 0;
  private holds = new Set<symbol>();
  private confirmedUntil = 0;

  protectConfirmation() {
    // EdgeSphereModule schedules its own off after the acknowledged write.
    this.confirmedUntil = Date.now() + 10_000;
    this.refresh();
  }

  open(write: Write) {
    this.stop();
    const id = this.session = Symbol();
    this.write = write;
    this.active = this.connected = false;
    this.filter = 'tumu';
    return {
      update: (filter: DuyguFiltresi, active: boolean, connected: boolean) => {
        if (this.session !== id) return;
        if (filter === this.filter && active === this.active && connected === this.connected) return;
        this.filter = filter;
        this.active = active;
        this.connected = connected;
        if (!connected) this.lit = undefined;
        this.refresh();
      },
      close: () => {
        if (this.session !== id) return;
        this.stop();
        this.session = this.write = undefined;
      },
    };
  }

  // A hold can outlive screen focus (image picker, save or confirmed LED).
  hold() {
    const id = Symbol();
    this.holds.add(id);
    this.stop();
    return () => {
      if (this.holds.delete(id) && !this.holds.size) this.refresh();
    };
  }

  private cancel() {
    this.revision++;
    clearTimeout(this.timer);
    this.timer = undefined;
  }

  private stop() {
    this.cancel();
    if (this.lit && this.write) {
      this.lit = undefined;
      void this.write('off').catch(() => {});
    }
  }

  private refresh() {
    if (!this.write || !this.active || !this.connected || this.filter === 'tumu' || this.holds.size) {
      this.stop();
      return;
    }
    this.cancel();
    if (this.pending) return;
    const delay = this.confirmedUntil - Date.now();
    if (delay > 0) this.timer = setTimeout(() => this.refresh(), delay);
    else void this.tick();
  }

  private async tick() {
    if (!this.write || this.filter === 'tumu') return;
    const revision = this.revision;
    const command = this.lit === this.filter ? 'off' : this.filter;
    const previous = this.lit;
    // Reserve ownership before the ACK so blur can enqueue off immediately.
    this.lit = command === 'off' ? undefined : command;
    this.pending = true;
    let ok = false;
    try { ok = await this.write(command); } catch { /* retry only while focused */ }
    this.pending = false;
    if (revision !== this.revision) {
      this.refresh();
      return;
    }
    if (!ok) this.lit = previous;
    this.timer = setTimeout(() => void this.tick(), ok ? 1000 : 3000);
  }
}

export const galleryLight = new GalleryLight();
