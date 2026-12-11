export class LocalIntercom {
  private socket: WebSocket | null = null;
  private stream: MediaStream | null = null;
  private audio: AudioContext | null = null;
  private processor: ScriptProcessorNode | null = null;
  private nextPlayback = 0;

  async open(cameraId: string, closed: () => void) {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    try {
      const audio = new AudioContext();
      this.audio = audio;
      await audio.resume();
      const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const socket = new WebSocket(`${scheme}//${location.host}/ws/intercom/${encodeURIComponent(cameraId)}`);
      socket.binaryType = 'arraybuffer';
      this.socket = socket;
      await new Promise<void>((resolve, reject) => {
        socket.onopen = () => resolve();
        socket.onerror = () => reject(new Error('Intercom connection failed.'));
        socket.onclose = () => reject(new Error('Intercom connection closed.'));
      });
      socket.onclose = () => {
        this.close();
        closed();
      };
      socket.onmessage = event => this.play(event.data as ArrayBuffer);
      const source = audio.createMediaStreamSource(this.stream);
      const processor = audio.createScriptProcessor(1024, 1, 1);
      this.processor = processor;
      processor.onaudioprocess = event => {
        if (socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 16_400) return;
        const packet = new ArrayBuffer(4100);
        new DataView(packet).setUint32(0, audio.sampleRate);
        new Float32Array(packet, 4).set(event.inputBuffer.getChannelData(0));
        socket.send(packet);
      };
      source.connect(processor);
      processor.connect(audio.destination);
    } catch (error) {
      this.close();
      throw error;
    }
  }

  close() {
    const socket = this.socket;
    this.socket = null;
    if (socket) {
      socket.onclose = null;
      socket.close();
    }
    this.stream?.getTracks().forEach(track => track.stop());
    this.stream = null;
    this.processor?.disconnect();
    this.processor = null;
    if (this.audio && this.audio.state !== 'closed') void this.audio.close();
    this.audio = null;
    this.nextPlayback = 0;
  }

  private play(packet: ArrayBuffer) {
    const audio = this.audio;
    if (!audio || packet.byteLength !== 4100) return;
    const rate = new DataView(packet).getUint32(0);
    if (rate < 8000 || rate > 96000 || this.nextPlayback > audio.currentTime + 0.4) return;
    const buffer = audio.createBuffer(1, 1024, rate);
    buffer.getChannelData(0).set(new Float32Array(packet, 4));
    const source = audio.createBufferSource();
    source.buffer = buffer;
    source.connect(audio.destination);
    const start = Math.max(audio.currentTime + 0.01, this.nextPlayback);
    source.start(start);
    this.nextPlayback = start + buffer.duration;
  }
}
