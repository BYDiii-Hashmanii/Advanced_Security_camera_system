import { Injectable, inject, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import type { Account, AlertItem, CameraFeed, Clearance, Overview, PersonRecord, Sighting } from './contracts';


export interface DetectionBox {
  box: { x: number; y: number; w: number; h: number };
  label: string;
  status: string;
  confidence: string;
  personId: string | null;
}

@Injectable({ providedIn: 'root' })
export class SentinelAiService {
  private http = inject(HttpClient);
  private readonly apiUrl = '/api';

  private socket: WebSocket | null = null;
  private framePending = false;
  private slowTimer: ReturnType<typeof setTimeout> | null = null;
  private timeoutTimer: ReturnType<typeof setTimeout> | null = null;
  liveDetections = signal<DetectionBox[]>([]);
  wsConnected = signal(false);
  surveillanceError = signal('');
  surveillanceWarning = signal('');
  frameAnalyzed = signal(false);
  analysisSlow = signal(false);

  setup() {
    return this.http.get<{ needs_admin: boolean }>(`${this.apiUrl}/account/setup`);
  }

  account() {
    return this.http.get<Account>(`${this.apiUrl}/account/me`);
  }

  login(identity: string, password: string, remember: boolean) {
    return this.http.post<Account>(`${this.apiUrl}/account/login`, { identity, password, remember });
  }

  signup(payload: { name: string; email: string; phone: string; password: string; invite: string }) {
    return this.http.post<{ account: Account; recovery_code: string }>(`${this.apiUrl}/account/signup`, payload);
  }

  logout() {
    return this.http.post(`${this.apiUrl}/account/logout`, {});
  }

  recover(identity: string, code: string, password: string) {
    return this.http.post<{ recovery_code: string }>(`${this.apiUrl}/account/recover`, { identity, code, password });
  }

  changePassword(current: string, password: string) {
    return this.http.post(`${this.apiUrl}/account/password`, { current, password });
  }

  updateAccount(name: string, email: string) {
    return this.http.patch<Account>(`${this.apiUrl}/account/me`, { name, email });
  }

  updateAvatar(file: File) {
    const form = new FormData();
    form.set('file', file);
    return this.http.post<Account>(`${this.apiUrl}/account/avatar`, form);
  }

  invite(recipient: string) {
    return this.http.post<{ invite: string }>(`${this.apiUrl}/account/invite`, { recipient });
  }

  passkeyRegistration() {
    return this.http.post<{ request_id: string; options: PublicKeyCredentialCreationOptionsJSON }>(
      '/api/passkeys/register/options', {});
  }

  registerPasskey(requestId: string, credential: PublicKeyCredential) {
    return this.http.post('/api/passkeys/register/verify', { request_id: requestId, credential: credential.toJSON() });
  }

  passkeyLogin() {
    return this.http.post<{ request_id: string; options: PublicKeyCredentialRequestOptionsJSON }>(
      '/api/passkeys/login/options', {});
  }

  verifyPasskey(requestId: string, credential: PublicKeyCredential) {
    return this.http.post<Account>('/api/passkeys/login/verify', { request_id: requestId, credential: credential.toJSON() });
  }

  overview() {
    return this.http.get<Overview>(`${this.apiUrl}/overview`);
  }

  unknownSightings() {
    return this.http.get<Sighting[]>(`${this.apiUrl}/sightings/unknown`);
  }

  recentSightings() {
    return this.http.get<Sighting[]>(`${this.apiUrl}/sightings/recent`);
  }

  reviewSighting(id: number, personId: string | null = null) {
    return this.http.post(`${this.apiUrl}/sightings/${id}/review`, { person_id: personId });
  }

  personSightings(id: string) {
    return this.http.get<Sighting[]>(`${this.apiUrl}/people/${encodeURIComponent(id)}/sightings`);
  }

  clearances(id: string) {
    return this.http.get<Clearance[]>(`${this.apiUrl}/people/${encodeURIComponent(id)}/clearance`);
  }

  saveClearance(id: string, request: Partial<Clearance>) {
    return this.http.put(`${this.apiUrl}/people/${encodeURIComponent(id)}/clearance`, request);
  }

  dossier(id: string, password: string) {
    return this.http.post(`${this.apiUrl}/people/${encodeURIComponent(id)}/dossier`, { password },
      { responseType: 'blob' });
  }

  dismissAlert(id: string) {
    return this.http.delete(`${this.apiUrl}/alerts/${encodeURIComponent(id)}`);
  }

  cameraAction(action: string, cameraId: string) {
    return this.http.post(`${this.apiUrl}/camera-actions`, { action, camera_id: cameraId === 'Webcam' ? null : cameraId });
  }

  getPeople() {
    return this.http.get<PersonRecord[]>(`${this.apiUrl}/people`);
  }

  enrollPerson(formData: FormData) {
    return this.http.post<PersonRecord>(`${this.apiUrl}/enroll`, formData);
  }

  deletePerson(id: string) {
    return this.http.delete(`${this.apiUrl}/people/${encodeURIComponent(id)}`);
  }

  setPersonStatus(id: string, status: PersonRecord['status']) {
    return this.http.patch<PersonRecord>(`${this.apiUrl}/people/${encodeURIComponent(id)}/status`, { status });
  }

  personAvatar(person: PersonRecord): string {
    return person.avatar ?? 'favicon.ico';
  }

  getCameras() {
    return this.http.get<CameraFeed[]>(`${this.apiUrl}/cameras`);
  }

  addCamera(camera: Pick<CameraFeed, 'name' | 'location' | 'zone' | 'resolution'> & {
    device_id?: string; server_index?: number | null;
  }) {
    return this.http.post<CameraFeed>(`${this.apiUrl}/cameras`, camera);
  }

  deleteCamera(id: string) {
    return this.http.delete(`${this.apiUrl}/cameras/${encodeURIComponent(id)}`);
  }

  cameraStream(id: string) {
    return `${this.apiUrl}/cameras/${encodeURIComponent(id)}/stream`;
  }

  cameraSnapshot(id: string) {
    return this.http.get(`${this.apiUrl}/cameras/${encodeURIComponent(id)}/snapshot`, { responseType: 'blob' });
  }

  saveAlertRule(personId: string, recipient: string, cameraId: string | null) {
    return this.http.post(`${this.apiUrl}/alert-rules`, { person_id: personId, recipient, camera_id: cameraId });
  }

  getAlerts() {
    return this.http.get<AlertItem[]>(`${this.apiUrl}/alerts`);
  }

  markAllAlertsRead() {
    return this.http.post(`${this.apiUrl}/alerts/mark-read`, {});
  }

  connectSurveillanceSocket(): void {
    if (this.socket && this.socket.readyState <= WebSocket.OPEN) return;

    this.disconnectSocket();
    const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(`${scheme}//${location.host}/ws/surveillance`);
    this.socket = socket;
    socket.onopen = () => {
      if (this.socket !== socket) return;
      this.clearFrameTimers();
      this.wsConnected.set(true);
    };
    socket.onclose = () => {
      if (this.socket === socket) this.failSurveillance('The face-analysis connection closed. Stop and restart the feed.');
    };
    this.timeoutTimer = setTimeout(() => this.failSurveillance('Could not connect to face analysis. Stop and restart the feed.'), 12000);
    socket.onmessage = (event) => {
      if (this.socket !== socket) return;
      this.clearFrameTimers();
      this.framePending = false;
      try {
        const payload = JSON.parse(event.data);
        this.surveillanceError.set(payload.error || '');
        this.surveillanceWarning.set(payload.warning || '');
        this.liveDetections.set(payload.detections || []);
        this.frameAnalyzed.set(!payload.error);
      } catch {
        this.failSurveillance('Sentinel returned an unreadable face-analysis response. Restart the feed.');
      }
    };
  }

  canSendFrame(): boolean {
    return this.socket?.readyState === WebSocket.OPEN && !this.framePending;
  }

  sendFrame(frame: string, cameraId: string): void {
    if (this.socket?.readyState === WebSocket.OPEN && !this.framePending) {
      this.framePending = true;
      this.socket.send(JSON.stringify({ frame, camera_id: cameraId }));
      this.slowTimer = setTimeout(() => this.analysisSlow.set(true), 8000);
      this.timeoutTimer = setTimeout(() => this.failSurveillance('Face analysis timed out. Restart the feed and check the server log if it happens again.'), 60000);
    }
  }

  private clearFrameTimers() {
    if (this.slowTimer !== null) clearTimeout(this.slowTimer);
    if (this.timeoutTimer !== null) clearTimeout(this.timeoutTimer);
    this.slowTimer = this.timeoutTimer = null;
    this.analysisSlow.set(false);
  }

  private failSurveillance(message: string) {
    this.disconnectSocket();
    this.surveillanceError.set(message);
  }

  disconnectSocket(): void {
    this.clearFrameTimers();
    const socket = this.socket;
    this.socket = null;
    socket?.close();
    this.framePending = false;
    this.wsConnected.set(false);
    this.frameAnalyzed.set(false);
    this.surveillanceError.set('');
    this.surveillanceWarning.set('');
    this.liveDetections.set([]);
  }
}
