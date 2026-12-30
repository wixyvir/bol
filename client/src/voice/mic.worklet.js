// Runs on the audio thread: hands the microphone's samples to the page in small batches.
const BATCH = 1024;

class MicTap extends AudioWorkletProcessor {
  batch = new Float32Array(BATCH);
  filled = 0;

  process([input]) {
    const samples = input?.[0];
    if (!samples) return true;
    for (const sample of samples) {
      this.batch[this.filled++] = sample;
      if (this.filled < BATCH) continue;
      this.port.postMessage(this.batch, [this.batch.buffer]);
      this.batch = new Float32Array(BATCH);
      this.filled = 0;
    }
    return true;
  }
}

registerProcessor("mic-tap", MicTap);
