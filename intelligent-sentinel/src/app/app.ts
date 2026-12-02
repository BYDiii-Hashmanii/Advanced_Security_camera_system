import { Component, signal, computed, inject, ViewChild, ElementRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { SentinelAiService } from './sentinel-ai.service';

type ScreenView =
  | 'login'
  | 'signup'
  | 'recovery'
  | 'dashboard'
  | 'live'
  | 'records'
  | 'unknowns'
  | 'notifications'
  | 'person-detail'
  | 'add-person'
  | 'grant-access'
  | 'remove-person'
  | 'family-access'
  | 'settings'
  | 'account-settings';

interface PersonRecord {
  id: string;
  name: string;
  role: 'Staff' | 'Visitor' | 'Family' | 'Driver';
  status: 'Known' | 'Unknown' | 'Family Member' | 'Known But Restricted';
  dateLabel: string;
  department: string;
  avatar: string;
  phone?: string;
  alertRecipient?: string;
}

interface CameraFeed {
  id: string;
  name: string;
  location: 'Home' | 'Office';
  zone: string;
  resolution: string;
  status: string;
  online: boolean;
  detectedSubject?: string;
  confidence?: string;
}

interface AlertItem {
  id: string;
  severity: 'critical' | 'warning' | 'info';
  title: string;
  time: string;
  camera: string;
  description: string;
  confidence?: string;
  zone?: string;
  unread: boolean;
}

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App {
  private aiService = inject(SentinelAiService);

  @ViewChild('webcamVideo') webcamVideo!: ElementRef<HTMLVideoElement>;
  @ViewChild('overlayCanvas') overlayCanvas!: ElementRef<HTMLCanvasElement>;

  activeScreen = signal<ScreenView>('login');
  mobileDrawerOpen = signal(false);
  showPassword = signal(false);
  recoveryMode = signal<'email' | 'phone'>('email');
  toastMessage = signal('');

  // Admin Profile State (Name, Email & Profile Picture)
  adminName = signal('Ali Raza');
  adminEmail = signal('admin@security.com');
  adminAvatar = signal('https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d?w=160&h=160&fit=crop&crop=face');

  loginEmail = 'admin@security.com';
  loginPassword = '••••••••••••';

  // Camera, Webcam & Video Test State
  webcamActive = signal(false);
  zoomedIn = signal(false);
  alarmTriggered = signal(false);
  cameraLocationFilter = signal<'All' | 'Home' | 'Office'>('All');
  selectedFaceFile: File | null = null;
  private frameTimer: any = null;

  // Add Camera Modal State
  showAddCameraModal = signal(false);
  newCameraName = '';
  newCameraLocation: 'Home' | 'Office' = 'Home';
  newCameraZone = '';
  newCameraResolution = '1080p';

  // Targeted Person -> Special Recipient Alert State
  newPersonAlertRecipient = '';
  watchTargetName = signal('');
  watchRecipient = signal('Ali Raza (Chief Security Officer)');
  private lastNotifiedTimestamps: Record<string, number> = {};

  cameras = signal<CameraFeed[]>([
    { id: 'CAM 01', name: 'Main Entrance', location: 'Home', zone: 'Villa Front', resolution: '1080p', status: 'Motion detected', online: true, detectedSubject: 'Sara Ahmed • 98.4% Match' },
    { id: 'CAM 02', name: 'Driveway Gate', location: 'Home', zone: 'North Gate', resolution: '1080p', status: 'Live standby', online: true, detectedSubject: 'Perimeter Clear • 99.1%' },
    { id: 'CAM 03', name: 'Backyard Perimeter', location: 'Home', zone: 'Garden', resolution: '1080p', status: 'Live standby', online: true, detectedSubject: 'No Motion' },
    { id: 'CAM 04', name: 'Reception Lobby', location: 'Office', zone: '1F Atrium', resolution: '4K', status: '4K Active', online: true, detectedSubject: 'Ali Khan • Authorized' },
    { id: 'CAM 05', name: 'Corridor 2F', location: 'Office', zone: 'Operations', resolution: '2K', status: 'Standby', online: false },
    { id: 'CAM 06', name: 'Parking Bay', location: 'Office', zone: 'Basement', resolution: 'IR Night', status: 'IR Night Active', online: true },
  ]);

  selectedCamera = signal<CameraFeed>(this.cameras()[0]);

  filteredCameras = computed(() => {
    const loc = this.cameraLocationFilter();
    const list = this.cameras();
    return loc === 'All' ? list : list.filter(c => c.location === loc);
  });

  // Directory & People State
  searchQuery = signal('');
  recordStatusFilter = signal('All');

  people = signal<PersonRecord[]>([
    { id: '00123', name: 'Ali Khan', role: 'Staff', status: 'Known', dateLabel: 'Added: 2022-09-10 11:15 AM', department: 'Gate Alpha • Operations', avatar: 'https://images.unsplash.com/photo-1500648767791-00dcc994a43e?w=120&h=120&fit=crop&crop=face' },
    { id: '00124', name: 'Sara Ahmed', role: 'Visitor', status: 'Unknown', dateLabel: 'Detected: 2023-06-20 09:42 AM', department: 'Facilities Mgmt', avatar: 'https://images.unsplash.com/photo-1494790108377-be9c29b29330?w=120&h=120&fit=crop&crop=face' },
    { id: '00125', name: 'Bilal Ahmed', role: 'Family', status: 'Family Member', dateLabel: 'Verified: 2023-05-15 04:21 PM', department: 'Home Villa • Family', avatar: 'https://images.unsplash.com/photo-1506794778202-cad84cf45f1d?w=120&h=120&fit=crop&crop=face' },
    { id: '00126', name: 'Fatima Noor', role: 'Staff', status: 'Known', dateLabel: 'Added: 2022-08-19 11:30 AM', department: 'Executive Support', avatar: 'https://images.unsplash.com/photo-1573496359142-b8d87734a5a2?w=120&h=120&fit=crop&crop=face' },
    { id: '00127', name: 'Usman Tariq', role: 'Driver', status: 'Known But Restricted', dateLabel: 'Restricted: 2022-08-11 08:42 AM', department: 'Perimeter Watch', avatar: 'https://images.unsplash.com/photo-1519085360753-af0119f7cbe7?w=120&h=120&fit=crop&crop=face' },
  ]);

  selectedPerson = signal<PersonRecord>(this.people()[0]);

  filteredPeople = computed(() => {
    const q = this.searchQuery().toLowerCase();
    const status = this.recordStatusFilter();
    return this.people().filter(p => {
      const matchesStatus = status === 'All' || p.status === status;
      const matchesQuery = !q || p.name.toLowerCase().includes(q) || p.id.includes(q) || p.status.toLowerCase().includes(q);
      return matchesStatus && matchesQuery;
    });
  });

  // Unknown Triage Queue
  unknownQueue = signal([
    { code: '#8921', cam: 'Cam 01', tag: 'SCAN', time: 'Today, 10:42 AM', location: 'Front Gate Cam #1', match: '0% Match', conf: '94.2%' },
    { code: '#8920', cam: 'Cam 03', tag: 'ACQUIRED', time: 'Today, 08:15 AM', location: 'Backyard Perimeter #3', match: 'Unmatched', conf: '88.6%' },
    { code: '#8918', cam: 'Cam 04', tag: 'MATCHED 12%', time: 'Today, 07:49 AM', location: 'Main Lobby East', match: 'Low Sim', conf: '96.8%' },
  ]);

  // Notifications
  alertFilter = signal('all');
  alerts = signal<AlertItem[]>([
    { id: 'a1', severity: 'critical', title: 'Unrecognized Perimeter Motion', time: '2 min ago', camera: 'Cam 04 (Side Gate)', description: 'Motion alert triggered at side perimeter gate after scheduled hours.', unread: true },
    { id: 'a2', severity: 'warning', title: 'Unidentified Person at Entrance', time: '18 min ago', camera: 'Cam 01 (Villa Front)', description: 'Unrecognized face near main entrance door intercom for >45s. No biometric record found.', unread: true },
    { id: 'a3', severity: 'info', title: 'Family Member Entry Verified', time: '42 min ago', camera: 'Cam 01 (Main Gate)', description: 'Bilal Ahmed verified via 512D facial vector (99.4% confidence).', unread: false },
  ]);

  filteredAlerts = computed(() => {
    const f = this.alertFilter();
    return f === 'all' ? this.alerts() : this.alerts().filter(a => a.severity === f);
  });

  // Add / Remove / Family Member / Master Password State
  newPersonName = '';
  newPersonId = '';
  newPersonPhone = '';
  newPersonType = signal<'Known' | 'Unknown' | 'Family Member' | 'Known But Restricted'>('Known');
  selectedProperty = signal('Home Villa');
  selectedIds = signal<string[]>(['00125']);
  familyAccessTier = signal('Full Home Access');
  familyTargetId = signal('00125');
  showMasterPasswordForm = signal(false);
  currentMasterPass = '';
  newMasterPass = '';

  isAuthScreen = computed(() => ['login', 'signup', 'recovery'].includes(this.activeScreen()));

  pageTitle = computed(() => {
    const titles: Record<ScreenView, string> = {
      login: 'Login',
      signup: 'Sign Up',
      recovery: 'Password Recovery',
      dashboard: 'Dashboard',
      live: 'Live Surveillance',
      records: 'Records Directory',
      unknowns: 'Unknown Persons',
      notifications: 'Notifications',
      'person-detail': 'Person Detail',
      'add-person': 'Add Person',
      'grant-access': 'Grant Access Clearance',
      'remove-person': 'Remove Person',
      'family-access': 'Family Member Access',
      settings: 'Settings',
      'account-settings': 'Account Settings',
    };
    return titles[this.activeScreen()];
  });

  navigate(screen: ScreenView) {
    this.activeScreen.set(screen);
    this.mobileDrawerOpen.set(false);
  }

  loginAdmin() {
    this.navigate('dashboard');
    this.triggerToast(`Authenticated as Master Administrator (${this.adminName()})`);
  }

  onAdminAvatarSelected(event: Event) {
    const input = event.target as HTMLInputElement;
    if (!input.files || input.files.length === 0) return;

    const file = input.files[0];
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        this.adminAvatar.set(reader.result);
        this.triggerToast('Admin profile picture updated!');
      }
    };
    reader.readAsDataURL(file);
  }

  saveAdminProfile() {
    if (!this.adminName().trim()) {
      this.adminName.set('Ali Raza');
    }
    this.triggerToast(`Profile updated for ${this.adminName()}!`);
  }

  addNewCamera() {
    if (!this.newCameraName.trim()) {
      this.triggerToast('Please enter a camera location name');
      return;
    }
    const nextNum = String(this.cameras().length + 1).padStart(2, '0');
    const createdCam: CameraFeed = {
      id: `CAM ${nextNum}`,
      name: this.newCameraName.trim(),
      location: this.newCameraLocation,
      zone: this.newCameraZone.trim() || `${this.newCameraLocation} Perimeter`,
      resolution: this.newCameraResolution,
      status: 'Live online',
      online: true,
      detectedSubject: 'Scanning Perimeter...',
    };

    this.cameras.update(list => [...list, createdCam]);
    this.selectedCamera.set(createdCam);
    this.newCameraName = '';
    this.newCameraZone = '';
    this.showAddCameraModal.set(false);
    this.triggerToast(`${createdCam.id} (${createdCam.name}) added to ${createdCam.location} cameras!`);
  }

  removeCamera(camId: string, event: Event) {
    event.stopPropagation();
    if (this.cameras().length <= 1) return;
    this.cameras.update(list => list.filter(c => c.id !== camId));
    if (this.selectedCamera().id === camId) {
      this.selectedCamera.set(this.cameras()[0]);
    }
    this.triggerToast(`${camId} removed`);
  }

  viewPerson(person: PersonRecord) {
    this.selectedPerson.set(person);
    this.navigate('person-detail');
  }

  onFaceFileSelected(event: Event) {
    const input = event.target as HTMLInputElement;
    if (input.files && input.files.length > 0) {
      this.selectedFaceFile = input.files[0];
    }
  }

  saveNewPerson() {
    if (!this.newPersonName.trim()) return;
    const recipient = this.newPersonAlertRecipient.trim() || undefined;

    if (this.selectedFaceFile) {
      const formData = new FormData();
      formData.append('name', this.newPersonName.trim());
      formData.append('person_id', this.newPersonId.trim());
      formData.append('status', this.newPersonType());
      formData.append('file', this.selectedFaceFile);

      this.aiService.enrollPerson(formData).subscribe({
        next: (created) => {
          this.people.update(list => [{ ...created, alertRecipient: recipient }, ...list]);
          this.newPersonName = '';
          this.newPersonId = '';
          this.newPersonPhone = '';
          this.newPersonAlertRecipient = '';
          this.selectedFaceFile = null;
          this.navigate('records');
          this.triggerToast(`${created.name} enrolled in DeepFace database!`);
        },
        error: () => this.triggerToast('Could not reach Python FastAPI server on port 8000'),
      });
      return;
    }

    const created: PersonRecord = {
      id: this.newPersonId.trim() || String(Math.floor(10000 + Math.random() * 90000)),
      name: this.newPersonName.trim(),
      role: this.newPersonType() === 'Family Member' ? 'Family' : 'Staff',
      status: this.newPersonType(),
      dateLabel: 'Added: Just now',
      department: this.newPersonType() === 'Family Member' ? 'Home Villa • Family' : 'General Clearance',
      avatar: 'https://images.unsplash.com/photo-1534528741775-53994a69daeb?w=120&h=120&fit=crop&crop=face',
      alertRecipient: recipient,
    };
    this.people.update(list => [created, ...list]);
    this.newPersonName = '';
    this.newPersonId = '';
    this.newPersonPhone = '';
    this.newPersonAlertRecipient = '';
    this.navigate('records');
    this.triggerToast(`${created.name} added to Sentinel directory`);
  }

  async toggleWebcam() {
    if (this.webcamActive()) {
      clearInterval(this.frameTimer);
      const video = this.webcamVideo.nativeElement;
      const stream = video.srcObject as MediaStream;
      stream?.getTracks().forEach(track => track.stop());
      video.srcObject = null;
      video.pause();
      this.aiService.disconnectSocket();
      this.webcamActive.set(false);
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480 } });
      const video = this.webcamVideo.nativeElement;
      video.src = '';
      video.srcObject = stream;
      video.play();
      this.webcamActive.set(true);
      this.aiService.connectSurveillanceSocket();

      const captureCanvas = document.createElement('canvas');
      captureCanvas.width = 640;
      captureCanvas.height = 480;
      const capCtx = captureCanvas.getContext('2d')!;

      this.frameTimer = setInterval(() => {
        if (video.readyState >= video.HAVE_CURRENT_DATA) {
          capCtx.drawImage(video, 0, 0, 640, 480);
          this.aiService.sendFrame(captureCanvas.toDataURL('image/jpeg', 0.7));
          this.drawDetectionsOverlay();
        }
      }, 350);
    } catch {
      this.triggerToast('Camera unavailable—use Upload Test Video instead');
    }
  }

  onTestVideoSelected(event: Event) {
    const input = event.target as HTMLInputElement;
    if (!input.files || input.files.length === 0) return;

    clearInterval(this.frameTimer);
    const video = this.webcamVideo.nativeElement;
    const existingStream = video.srcObject as MediaStream;
    existingStream?.getTracks().forEach(track => track.stop());

    const file = input.files[0];
    video.srcObject = null;
    video.src = URL.createObjectURL(file);
    video.loop = true;
    video.muted = true;
    video.play();

    this.webcamActive.set(true);
    this.aiService.connectSurveillanceSocket();
    this.triggerToast(`Streaming test video: ${file.name}`);

    const captureCanvas = document.createElement('canvas');
    captureCanvas.width = 640;
    captureCanvas.height = 480;
    const capCtx = captureCanvas.getContext('2d')!;

    this.frameTimer = setInterval(() => {
      if (!video.paused && !video.ended && video.readyState >= video.HAVE_CURRENT_DATA) {
        capCtx.drawImage(video, 0, 0, 640, 480);
        this.aiService.sendFrame(captureCanvas.toDataURL('image/jpeg', 0.7));
        this.drawDetectionsOverlay();
      }
    }, 350);
  }

  private drawDetectionsOverlay() {
    if (!this.overlayCanvas) return;
    const canvas = this.overlayCanvas.nativeElement;
    canvas.width = 640;
    canvas.height = 480;
    const ctx = canvas.getContext('2d')!;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    for (const det of this.aiService.liveDetections()) {
      const { x, y, w, h } = det.box;
      const isUnknown = det.status === 'Unknown';
      const isRestricted = det.status === 'Known But Restricted';

      ctx.strokeStyle = isRestricted ? '#7D4CDB' : isUnknown ? '#F39C12' : '#4FC3F7';
      ctx.lineWidth = 3;
      ctx.strokeRect(x, y, w, h);

      ctx.fillStyle = isRestricted ? '#7D4CDB' : isUnknown ? '#F39C12' : '#1F5FBF';
      const tag = `${det.label} • ${det.confidence}${isRestricted ? ' [RESTRICTED]' : ''}`;
      ctx.font = 'bold 13px Inter, sans-serif';
      ctx.fillRect(x, Math.max(0, y - 24), ctx.measureText(tag).width + 16, 24);
      ctx.fillStyle = '#FFFFFF';
      ctx.fillText(tag, x + 8, Math.max(16, y - 7));

      // Dispatch alert to Special Person if this specific face is detected
      if (!isUnknown) {
        const matchedPerson = this.people().find(
          p => p.name.toLowerCase() === det.label.toLowerCase()
        );
        const quickTarget = this.watchTargetName().trim().toLowerCase();
        const recipient =
          matchedPerson?.alertRecipient ||
          (quickTarget && det.label.toLowerCase().includes(quickTarget) ? this.watchRecipient() : '');

        if (recipient) {
          const now = Date.now();
          const lastSent = this.lastNotifiedTimestamps[det.label] || 0;
          if (now - lastSent > 15000) {
            this.lastNotifiedTimestamps[det.label] = now;
            const newAlert: AlertItem = {
              id: `al-${now}`,
              severity: isRestricted ? 'critical' : 'warning',
              title: `Priority Detection: ${det.label} → Alert Sent to ${recipient}`,
              time: 'Just now',
              camera: `${this.selectedCamera().id} (${this.selectedCamera().name})`,
              description: `${det.label} detected (${det.confidence}). Automated dispatch sent to ${recipient}.`,
              unread: true,
            };
            this.alerts.update(list => [newAlert, ...list]);
            this.triggerToast(`📩 Special Alert sent to ${recipient}: ${det.label} detected!`);
          }
        }
      }
    }
  }

  dismissUnknown(code: string, msg: string) {
    this.unknownQueue.update(q => q.filter(item => item.code !== code));
    this.triggerToast(`${code}: ${msg}`);
  }

  markAllAlertsRead() {
    this.alerts.update(list => list.map(a => ({ ...a, unread: false })));
    this.triggerToast('All alerts marked as read');
  }

  toggleSelectId(id: string) {
    this.selectedIds.update(ids => ids.includes(id) ? ids.filter(i => i !== id) : [...ids, id]);
  }

  removeSelectedPeople() {
    const count = this.selectedIds().length;
    for (const id of this.selectedIds()) {
      this.aiService.deletePerson(id).subscribe({ error: () => {} });
    }
    this.people.update(list => list.filter(p => !this.selectedIds().includes(p.id)));
    this.selectedIds.set([]);
    this.navigate('records');
    this.triggerToast(`${count} person record(s) removed`);
  }

  assignFamilyMember() {
    this.people.update(list =>
      list.map(p => p.id === this.familyTargetId() ? { ...p, status: 'Family Member', role: 'Family' } : p)
    );
    this.navigate('records');
    this.triggerToast(`Updated to Family Member (${this.familyAccessTier()})`);
  }

  updateMasterPassword() {
    if (!this.newMasterPass.trim()) {
      this.triggerToast('Please enter a new Master Password');
      return;
    }
    this.currentMasterPass = '';
    this.newMasterPass = '';
    this.showMasterPasswordForm.set(false);
    this.triggerToast('Master Password updated successfully!');
  }

  triggerToast(msg: string) {
    this.toastMessage.set(msg);
    setTimeout(() => {
      if (this.toastMessage() === msg) this.toastMessage.set('');
    }, 4000);
  }
}
