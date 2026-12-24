"use strict";
// 16-bit mono in pieces of 40 ms.
registerProcessor("colleo-mic", class extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.size = options.processorOptions.chunk;
    this.fresh();
  }

  fresh() {
    this.out = new DataView(new ArrayBuffer(this.size * 2));
    this.at = 0;
  }

  process([input]) {
    for (const v of input[0] || []) {
      const s = Math.max(-1, Math.min(1, v));
      this.out.setInt16(this.at * 2, Math.round(s < 0 ? s * 32768 : s * 32767), true);
      this.at += 1;
      if (this.at === this.size) {
        this.port.postMessage(this.out.buffer, [this.out.buffer]);
        this.fresh();
      }
    }
    return true;
  }
});
