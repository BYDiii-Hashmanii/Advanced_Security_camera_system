import { Injectable, inject, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';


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
  private readonly apiUrl = 'http://localhost:8000/api';
  private readonly wsUrl = 'ws://localhost:8000/ws/surveillance';

  private socket: WebSocket | null = null;
  liveDetections = signal<DetectionBox[]>([]);
  wsConnected = signal(false);

  getPeople(): Observable<any[]> {
    return this.http.get<any[]>(`${this.apiUrl}/people`);
  }

  enrollPerson(formData: FormData): Observable<any> {
    return this.http.post<any>(`${this.apiUrl}/enroll`, formData);
  }

  deletePerson(id: string): Observable<any> {
    return this.http.delete(`${this.apiUrl}/people/${id}`);
  }

  connectSurveillanceSocket(): void {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) return;

    this.socket = new WebSocket(this.wsUrl);
    this.socket.onopen = () => this.wsConnected.set(true);
    this.socket.onclose = () => this.wsConnected.set(false);
    this.socket.onmessage = (event) => {
      const payload = JSON.parse(event.data);
      this.liveDetections.set(payload.detections || []);
    };
  }

  sendFrame(base64Jpeg: string): void {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      this.socket.send(base64Jpeg);
    }
  }

  disconnectSocket(): void {
    this.socket?.close();
    this.socket = null;
    this.wsConnected.set(false);
  }
}
