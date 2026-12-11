import { Component, signal, computed, inject, ViewChild, ElementRef } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { forkJoin, of, catchError, finalize, firstValueFrom } from 'rxjs';
import { SentinelAiService } from './core/sentinel-api.service';
import type { Account, AlertItem, CameraFeed, Clearance, Overview, PersonRecord, Sighting } from './core/contracts';
import { LocalIntercom } from './core/local-intercom';
import { apiErrorMessages } from './core/api-errors';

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
  toastIsError = signal(false);
  authErrors = signal<string[]>([]);

  // Admin Profile State (Name, Email & Profile Picture)
  account = signal<Account | null>(null);
  isAdmin = computed(() => this.account()?.role === 'admin');
  needsAdmin = signal(false);
  serverOnline = signal<boolean | null>(null);
  adminName = signal('');
  adminEmail = signal('');
  adminAvatar = signal('favicon.ico');

  loginEmail = '';
  loginPassword = '';
  rememberLogin = false;
  signupName = '';
  signupEmail = '';
  signupPhone = '';
  signupPassword = '';
  signupConfirm = '';
  signupInvite = '';
  signupConsent = false;
  recoveryIdentity = '';
  recoveryInput = '';
  recoveryPassword = '';
  newRecoveryCode = signal('');
  signupComplete = signal(false);
  signupPending = signal(false);
  inviteRecipient = '';
  inviteCode = signal('');

  // Camera, Webcam & Video Test State
  webcamActive = signal(false);
  serverFeedActive = signal(false);
  zoomedIn = signal(false);
  alarmTriggered = signal(false);
  cameraLocationFilter = signal<'All' | 'Home' | 'Office'>('All');
  selectedFaceFile: File | null = null;
  private frameTimer: ReturnType<typeof setInterval> | null = null;
  private alertTimer: ReturnType<typeof setInterval> | null = null;

  // Add Camera Modal State
  showAddCameraModal = signal(false);
  newCameraName = '';
  newCameraLocation: 'Home' | 'Office' = 'Home';
  newCameraZone = '';
  newCameraResolution = '1080p';
  newCameraDevice = '';
  newServerCameraIndex: number | null = null;
  cameraDevices = signal<MediaDeviceInfo[]>([]);

  // Targeted Person -> Special Recipient Alert State
  newPersonAlertRecipient = '';
  watchTargetId = signal('');
  watchRecipient = signal('');
  cameras = signal<CameraFeed[]>([]);
  private readonly localCamera: CameraFeed = {
    id: 'Webcam', name: 'Local webcam', location: 'Home', zone: '', resolution: '480p',
    status: 'Available on this PC', online: false,
  };
  selectedCamera = signal(this.localCamera);
  detectorConnected = this.aiService.wsConnected;
  detectorError = this.aiService.surveillanceError;
  detectorWarning = this.aiService.surveillanceWarning;
  detectorStatus = computed(() => {
    if (this.aiService.analysisSlow()) return 'Face analysis is taking longer than usual.';
    if (!this.detectorConnected()) return 'Connecting to face analysis…';
    if (!this.aiService.frameAnalyzed()) return 'Waiting for the first face analysis result…';
    const faces = this.aiService.liveDetections();
    const target = this.tracePerson();
    if (!faces.length) return 'No face detected in the latest frame.';
    if (target && !faces.some(face => face.personId === target.id)) return 'Face detected. The selected person was not matched.';
    if (faces.every(face => face.status === 'Unknown')) return 'Face detected. No enrolled person matched.';
    return '';
  });
  unreadAlerts = computed(() => this.alerts().filter(alert => alert.unread).length);

  filteredCameras = computed(() => {
    const loc = this.cameraLocationFilter();
    const list = this.cameras();
    return loc === 'All' ? list : list.filter(c => c.location === loc);
  });

  // Directory & People State
  searchQuery = signal('');
  recordStatusFilter = signal('All');

  people = signal<PersonRecord[]>([]);
  selectedPerson = signal<PersonRecord | null>(null);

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
  overview = signal<Overview>({ total: 0, known: 0, unknown: 0, restricted: 0 });
  unknownQueue = signal<Sighting[]>([]);
  personHistory = signal<Sighting[]>([]);
  recentSightings = signal<Sighting[]>([]);
  showAllSightings = signal(false);
  tracePerson = signal<PersonRecord | null>(null);
  private triageEventId: number | null = null;
  private editingPersonId: string | null = null;
  readonly accessZones = ['Main Gate • Perimeter access', 'Front Door / Entrance • Keyless smart lock',
    'Garage & Driveway • Vehicle roller shutter'];
  clearances = signal<Clearance[]>([]);
  selectedZones = signal<string[]>([]);
  private alarmAudio: AudioContext | null = null;
  private intercom: LocalIntercom | null = null;
  private alarmCamera = 'Webcam';
  private intercomCamera: string | null = null;
  private intercomGeneration = 0;
  intercomActive = signal(false);

  alertFilter = signal('all');
  alerts = signal<AlertItem[]>([]);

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
  selectedIds = signal<string[]>([]);
  familyAccessTier = signal('Full Home Access');
  familyTargetId = signal('');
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

  ngOnInit() {
    this.loadSetup();
    this.aiService.account().subscribe({ next: account => this.openConsole(account), error: () => {} });
  }

  ngOnDestroy() {
    if (this.alertTimer) clearInterval(this.alertTimer);
    this.stopVideo();
    if (this.alarmAudio) void this.alarmAudio.close();
  }

  private loadSetup() {
    this.aiService.setup().subscribe({
      next: data => { this.needsAdmin.set(data.needs_admin); this.serverOnline.set(true); },
      error: () => this.serverOnline.set(false),
    });
  }

  navigate(screen: ScreenView) {
    if (!['login', 'signup', 'recovery'].includes(screen) && !this.account()) return;
    if (!this.isAdmin() && !['login', 'signup', 'recovery', 'notifications', 'settings', 'account-settings'].includes(screen)) return;
    if (this.activeScreen() === 'live' && screen !== 'live') this.stopVideo();
    if (this.activeScreen() !== screen) this.authErrors.set([]);
    this.activeScreen.set(screen);
    this.mobileDrawerOpen.set(false);
    if (screen === 'signup' || screen === 'login') this.loadSetup();
    if (screen === 'dashboard' || screen === 'unknowns') this.refreshMonitoring();
    if (screen === 'notifications') this.refreshAlerts();
    if (screen === 'live') this.refreshRecentSightings();
    if (screen === 'grant-access' && this.selectedPerson()) this.loadClearances(this.selectedPerson()!.id);
  }

  private showError(error: unknown, fallback: string) {
    const messages = apiErrorMessages(error, fallback);
    if (this.isAuthScreen()) this.authErrors.set(messages);
    else this.triggerToast(messages.join(' '), true);
  }

  private showAccount(account: Account) {
    this.account.set(account);
    this.adminName.set(account.name);
    this.adminEmail.set(account.email);
    this.adminAvatar.set(account.avatar ?? 'favicon.ico');
  }

  private openConsole(account: Account) {
    this.showAccount(account);
    this.navigate(account.role === 'admin' ? 'dashboard' : 'notifications');
    if (account.role === 'admin') {
      forkJoin({ people: this.aiService.getPeople(), cameras: this.aiService.getCameras() }).subscribe({
        next: ({ people, cameras }) => {
          this.people.set(people);
          this.cameras.set(cameras);
          this.selectedCamera.set(cameras[0] ?? this.localCamera);
        },
        error: () => this.triggerToast('Could not load the directory and cameras from the local server.'),
      });
    }
    this.refreshAlerts();
    if (!this.alertTimer) this.alertTimer = setInterval(() => {
      this.refreshAlerts();
      if (['dashboard', 'unknowns'].includes(this.activeScreen())) this.refreshMonitoring();
      if (this.activeScreen() === 'live') { this.refreshCameras(); this.refreshRecentSightings(); }
    }, 5000);
  }

  loginAdmin() {
    this.authErrors.set([]);
    if (!this.loginEmail.trim() || !this.loginPassword) {
      this.authErrors.set(['Enter your email or phone number and password.']);
      return;
    }
    this.aiService.login(this.loginEmail.trim(), this.loginPassword, this.rememberLogin).subscribe({
      next: account => { this.loginPassword = ''; this.openConsole(account); },
      error: response => this.showError(response, 'Could not sign in to the local server.'),
    });
  }

  registerAccount() {
    if (this.signupPending()) return;
    const name = this.signupName.trim();
    const email = this.signupEmail.trim();
    const invite = this.signupInvite.trim();
    const errors = [];
    if (!name) errors.push('Full name is required.');
    if (!/^[^@\s]+@[^@\s]+$/.test(email)) errors.push('Enter a valid email address.');
    if ([...this.signupPassword].length < 10) errors.push('Password must have at least 10 characters.');
    if (this.signupPassword !== this.signupConfirm) errors.push('Passwords must match.');
    if (!this.signupConsent) errors.push('Confirm that this account is stored on the local server.');
    if (this.serverOnline() === true && !this.needsAdmin() && !invite) errors.push('An invitation code is required.');
    this.authErrors.set(errors);
    if (errors.length) {
      return;
    }
    this.signupPending.set(true);
    this.aiService.signup({ name, email, phone: this.signupPhone.trim(),
      password: this.signupPassword, invite }).pipe(finalize(() => this.signupPending.set(false))).subscribe({
      next: ({ account, recovery_code }) => {
        this.showAccount(account);
        this.newRecoveryCode.set(recovery_code);
        this.signupComplete.set(true);
        this.signupPassword = '';
        this.signupConfirm = '';
      },
      error: response => this.showError(response, 'Could not create the account.'),
    });
  }

  finishSignup() {
    const account = this.account();
    if (!account) return;
    this.signupComplete.set(false);
    this.newRecoveryCode.set('');
    this.openConsole(account);
  }

  recoverAccount() {
    this.authErrors.set([]);
    this.aiService.recover(this.recoveryIdentity, this.recoveryInput, this.recoveryPassword).subscribe({
      next: data => {
        this.newRecoveryCode.set(data.recovery_code);
        this.recoveryInput = '';
        this.recoveryPassword = '';
        this.loginEmail = this.recoveryIdentity;
      },
      error: response => this.showError(response, 'Could not reset the password.'),
    });
  }

  signOut() {
    this.aiService.logout().subscribe({
      next: () => this.clearSession(),
      error: response => this.showError(response, 'Could not sign out.'),
    });
  }

  private clearSession() {
    this.stopVideo();
    if (this.alarmAudio) { void this.alarmAudio.close(); this.alarmAudio = null; this.alarmTriggered.set(false); }
    if (this.alertTimer) clearInterval(this.alertTimer);
    this.alertTimer = null;
    this.account.set(null);
    this.people.set([]);
    this.cameras.set([]);
    this.alerts.set([]);
    this.unknownQueue.set([]);
    this.selectedPerson.set(null);
    this.personHistory.set([]);
    this.selectedCamera.set(this.localCamera);
    this.inviteCode.set('');
    this.newRecoveryCode.set('');
    this.activeScreen.set('login');
    this.mobileDrawerOpen.set(false);
  }

  private refreshAlerts() {
    this.aiService.getAlerts().subscribe({
      next: alerts => {
        const incoming = alerts.find(alert => alert.unread && !this.alerts().some(old => old.id === alert.id));
        this.alerts.set(alerts);
        if (incoming && this.account()?.role === 'recipient') this.triggerToast(incoming.description);
      },
      error: response => { if (response.status === 401 && this.account()) this.clearSession(); },
    });
  }

  private refreshMonitoring() {
    if (!this.isAdmin()) return;
    this.aiService.overview().subscribe({ next: data => this.overview.set(data), error: () => {} });
    if (this.activeScreen() === 'unknowns') {
      this.aiService.unknownSightings().subscribe({ next: events => this.unknownQueue.set(events), error: () => {} });
    }
  }

  private refreshCameras() {
    this.aiService.getCameras().subscribe({ next: cameras => {
      this.cameras.set(cameras);
      const current = cameras.find(camera => camera.id === this.selectedCamera().id);
      if (current) this.selectedCamera.set(current);
    }, error: () => {} });
  }

  private refreshRecentSightings() {
    this.aiService.recentSightings().subscribe({ next: records => this.recentSightings.set(records), error: () => {} });
  }

  openSighting(event: Sighting) {
    const person = this.people().find(record => record.id === event.personId);
    if (person) this.viewPerson(person);
    else this.navigate('unknowns');
  }

  personAvatar(person: PersonRecord): string {
    return this.aiService.personAvatar(person);
  }

  onAdminAvatarSelected(event: Event) {
    const file = (event.target as HTMLInputElement).files?.[0];
    if (!file) return;
    this.aiService.updateAvatar(file).subscribe({
      next: account => {
        this.showAccount(account);
        if (account.avatar) this.adminAvatar.set(`${account.avatar}?v=${Date.now()}`);
        this.triggerToast('Profile picture saved.');
      },
      error: response => this.showError(response, 'Could not save the profile picture.'),
    });
  }

  saveAdminProfile() {
    this.aiService.updateAccount(this.adminName(), this.adminEmail()).subscribe({
      next: account => { this.showAccount(account); this.triggerToast('Profile saved.'); },
      error: response => this.showError(response, 'Could not save the profile.'),
    });
  }

  createRecipientInvite() {
    this.aiService.invite(this.inviteRecipient.trim()).subscribe({
      next: data => this.inviteCode.set(data.invite),
      error: response => this.showError(response, 'Could not create the invitation.'),
    });
  }

  async registerPasskey() {
    if (!window.isSecureContext || typeof PublicKeyCredential === 'undefined' || !PublicKeyCredential.parseCreationOptionsFromJSON) {
      this.triggerToast('Use a passkey-capable browser on localhost or trusted HTTPS.');
      return;
    }
    try {
      const request = await firstValueFrom(this.aiService.passkeyRegistration());
      const credential = await navigator.credentials.create({
        publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(request.options),
      });
      if (!(credential instanceof PublicKeyCredential)) return;
      await firstValueFrom(this.aiService.registerPasskey(request.request_id, credential));
      this.triggerToast('Device passkey registered.');
    } catch (error) {
      this.showError(error as { error?: { detail?: unknown } }, 'Could not register a device passkey.');
    }
  }

  async signInWithPasskey() {
    if (!window.isSecureContext || typeof PublicKeyCredential === 'undefined' || !PublicKeyCredential.parseRequestOptionsFromJSON) {
      this.triggerToast('Use a passkey-capable browser on localhost or trusted HTTPS.');
      return;
    }
    try {
      const request = await firstValueFrom(this.aiService.passkeyLogin());
      const credential = await navigator.credentials.get({
        publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(request.options),
      });
      if (!(credential instanceof PublicKeyCredential)) return;
      this.openConsole(await firstValueFrom(this.aiService.verifyPasskey(request.request_id, credential)));
    } catch (error) {
      this.showError(error as { error?: { detail?: unknown } }, 'Could not sign in with the device passkey.');
    }
  }

  async listCameraDevices() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: true });
      try {
        this.cameraDevices.set((await navigator.mediaDevices.enumerateDevices()).filter(item => item.kind === 'videoinput'));
      } finally {
        stream.getTracks().forEach(track => track.stop());
      }
    } catch {
      this.triggerToast('Could not list available cameras. Check browser camera permission.');
    }
  }

  async selectCamera(camera: CameraFeed) {
    const current = this.webcamVideo?.nativeElement;
    const restart = this.serverFeedActive() || (this.webcamActive() && Boolean(current?.srcObject));
    if (restart) this.stopVideo();
    else this.stopIntercom();
    this.selectedCamera.set(camera);
    if (restart) await this.toggleWebcam();
  }

  addNewCamera() {
    if (!this.newCameraName.trim()) {
      this.triggerToast('Please enter a camera location name');
      return;
    }
    this.aiService.addCamera({
      name: this.newCameraName.trim(), location: this.newCameraLocation,
      zone: this.newCameraZone.trim(), resolution: this.newCameraResolution, device_id: this.newCameraDevice,
      server_index: this.newServerCameraIndex,
    }).subscribe({
      next: camera => {
        this.cameras.update(list => [...list, camera]);
        void this.selectCamera(camera);
        this.newCameraName = '';
        this.newCameraZone = '';
        this.newCameraDevice = '';
        this.newServerCameraIndex = null;
        this.showAddCameraModal.set(false);
        this.triggerToast(`${camera.name} saved`);
      },
      error: response => this.showError(response, 'Could not save the camera.'),
    });
  }

  removeCamera(camId: string, event: Event) {
    event.stopPropagation();
    this.aiService.deleteCamera(camId).subscribe({
      next: () => {
        this.cameras.update(list => list.filter(camera => camera.id !== camId));
        if (this.selectedCamera().id === camId) void this.selectCamera(this.cameras()[0] ?? this.localCamera);
        this.triggerToast(`${camId} removed`);
      },
      error: response => this.showError(response, 'Could not remove the camera.'),
    });
  }

  saveWatchRule() {
    const personId = this.watchTargetId();
    const recipient = this.watchRecipient().trim();
    if (!personId || !recipient) return;
    const cameraId = this.selectedCamera().id;
    this.aiService.saveAlertRule(personId, recipient, cameraId === 'Webcam' ? null : cameraId).subscribe({
      next: () => this.triggerToast(`Saved alert rule for ${recipient}`),
      error: response => this.showError(response, 'Could not save the alert rule.'),
    });
  }

  viewPerson(person: PersonRecord) {
    this.selectedPerson.set(person);
    this.personHistory.set([]);
    this.navigate('person-detail');
    this.aiService.personSightings(person.id).subscribe({
      next: history => { if (this.selectedPerson()?.id === person.id) this.personHistory.set(history); },
      error: response => this.showError(response, 'Could not load detection history.'),
    });
  }

  openPersonForm(person?: PersonRecord, event?: Sighting) {
    this.editingPersonId = person?.id ?? null;
    this.triageEventId = event?.id ?? null;
    this.newPersonName = person?.name ?? '';
    this.newPersonId = person?.id ?? '';
    this.newPersonPhone = person?.phone ?? '';
    this.newPersonAlertRecipient = person?.alertRecipient ?? '';
    this.newPersonType.set(person?.status ?? 'Known');
    this.selectedFaceFile = null;
    this.navigate('add-person');
  }

  editingPerson() {
    return this.editingPersonId !== null;
  }

  trace(person: PersonRecord) {
    this.tracePerson.set(person);
    this.navigate('live');
  }

  onFaceFileSelected(event: Event) {
    const input = event.target as HTMLInputElement;
    if (input.files && input.files.length > 0) {
      this.selectedFaceFile = input.files[0];
    }
  }

  saveNewPerson() {
    const name = this.newPersonName.trim();
    if (!name) return;
    const form = new FormData();
    form.append('name', name);
    form.append('person_id', this.editingPersonId ?? this.newPersonId.trim());
    if (this.editingPersonId && this.selectedPerson()?.id === this.editingPersonId) {
      form.append('department', this.selectedPerson()!.department);
      form.append('replace_recipient', 'true');
    }
    form.append('phone', this.newPersonPhone.trim());
    form.append('status', this.newPersonType());
    form.append('alert_recipient', this.newPersonAlertRecipient.trim());
    if (this.selectedFaceFile) form.append('file', this.selectedFaceFile);

    this.aiService.enrollPerson(form).subscribe({
      next: person => {
        this.people.update(list => [person, ...list.filter(item => item.id !== person.id)]);
        this.newPersonName = '';
        this.newPersonId = '';
        this.newPersonPhone = '';
        this.newPersonAlertRecipient = '';
        this.selectedFaceFile = null;
        const eventId = this.triageEventId;
        this.triageEventId = null;
        this.editingPersonId = null;
        if (eventId !== null) {
          this.aiService.reviewSighting(eventId, person.id).subscribe({
            next: () => this.navigate('unknowns'),
            error: response => this.showError(response, 'The person was saved. The sighting could not be linked.'),
          });
        } else {
          this.navigate('records');
        }
        this.triggerToast(`${person.name} saved to the directory`);
      },
      error: response => this.showError(response, 'Could not save the person to the local server.'),
    });
  }

  private stopVideo() {
    if (this.frameTimer) clearInterval(this.frameTimer);
    this.frameTimer = null;
    const video = this.webcamVideo?.nativeElement;
    if (video) {
      const stream = video.srcObject as MediaStream | null;
      stream?.getTracks().forEach(track => track.stop());
      if (video.src.startsWith('blob:')) URL.revokeObjectURL(video.src);
      video.pause();
      video.srcObject = null;
      video.removeAttribute('src');
    }
    this.aiService.disconnectSocket();
    this.stopIntercom();
    this.serverFeedActive.set(false);
    this.webcamActive.set(false);
  }

  async toggleWebcam() {
    if (this.webcamActive()) {
      this.stopVideo();
      return;
    }
    if (this.selectedCamera().serverCamera) {
      this.serverFeedActive.set(true);
      this.webcamActive.set(true);
      return;
    }

    try {
      const { deviceId, resolution } = this.selectedCamera();
      const height = resolution === '4K' ? 2160 : resolution === '2K' ? 1440 : resolution === '1080p' ? 1080 : 480;
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { height: { ideal: height }, ...(deviceId ? { deviceId: { exact: deviceId } } : {}) },
      });
      if (this.activeScreen() !== 'live') {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      const video = this.webcamVideo.nativeElement;
      video.srcObject = stream;
      await video.play();
      this.webcamActive.set(true);
      this.startFrameCapture(video);
    } catch {
      this.stopVideo();
      this.triggerToast('Camera unavailable—use Upload Test Video instead');
    }
  }

  onTestVideoSelected(event: Event) {
    const input = event.target as HTMLInputElement;
    if (!input.files || input.files.length === 0) return;

    this.stopVideo();
    const video = this.webcamVideo.nativeElement;

    const file = input.files[0];
    video.srcObject = null;
    video.src = URL.createObjectURL(file);
    video.loop = true;
    video.muted = true;
    void video.play().catch(() => {
      this.stopVideo();
      this.triggerToast('Could not play the selected video.');
    });

    this.webcamActive.set(true);
    this.startFrameCapture(video);
    this.triggerToast(`Streaming test video: ${file.name}`);
  }

  private startFrameCapture(video: HTMLVideoElement) {
    const captureCanvas = document.createElement('canvas');
    const context = captureCanvas.getContext('2d')!;
    this.aiService.connectSurveillanceSocket();

    this.frameTimer = setInterval(() => {
      if (video.paused || video.ended || video.readyState < video.HAVE_CURRENT_DATA || !video.videoWidth || !video.videoHeight) return;
      if (this.aiService.canSendFrame()) {
        // Preserve facial geometry and keep the overlay in the analyzed frame's coordinate system.
        const scale = Math.min(1, 1280 / Math.max(video.videoWidth, video.videoHeight));
        const width = Math.max(1, Math.round(video.videoWidth * scale));
        const height = Math.max(1, Math.round(video.videoHeight * scale));
        if (captureCanvas.width !== width || captureCanvas.height !== height) {
          captureCanvas.width = width;
          captureCanvas.height = height;
        }
        context.drawImage(video, 0, 0, width, height);
        this.aiService.sendFrame(captureCanvas.toDataURL('image/jpeg', 0.85), this.selectedCamera().id);
      }
      this.drawDetectionsOverlay(captureCanvas.width, captureCanvas.height);
    }, 350);
  }

  private drawDetectionsOverlay(width: number, height: number) {
    if (!this.overlayCanvas) return;
    const canvas = this.overlayCanvas.nativeElement;
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const ctx = canvas.getContext('2d')!;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    for (const det of this.aiService.liveDetections()) {
      if (this.tracePerson() && det.personId !== this.tracePerson()?.id) continue;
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

    }
  }

  dismissUnknown(id: number) {
    this.aiService.reviewSighting(id).subscribe({
      next: () => { this.unknownQueue.update(queue => queue.filter(event => event.id !== id)); this.refreshMonitoring(); },
      error: response => this.showError(response, 'Could not dismiss the sighting.'),
    });
  }

  dismissAlert(id: string) {
    this.aiService.dismissAlert(id).subscribe({
      next: () => this.refreshAlerts(),
      error: response => this.showError(response, 'Could not dismiss the alert.'),
    });
  }

  watchAlertCamera(alert: AlertItem) {
    const camera = this.cameras().find(item => item.name === alert.camera);
    if (camera) void this.selectCamera(camera);
    this.tracePerson.set(null);
    this.navigate('live');
  }

  markAllAlertsRead() {
    this.aiService.markAllAlertsRead().subscribe({
      next: () => this.refreshAlerts(),
      error: response => this.showError(response, 'Could not update the alerts.'),
    });
  }

  toggleSelectId(id: string) {
    this.selectedIds.update(ids => ids.includes(id) ? ids.filter(i => i !== id) : [...ids, id]);
  }

  removeSelectedPeople() {
    const ids = this.selectedIds();
    if (!ids.length) return;
    forkJoin(ids.map(id => this.aiService.deletePerson(id).pipe(catchError(() => of(null))))).subscribe(results => {
      const deleted = new Set(ids.filter((_, index) => results[index] !== null));
      this.people.update(list => list.filter(person => !deleted.has(person.id)));
      this.selectedIds.set(ids.filter(id => !deleted.has(id)));
      if (this.selectedPerson() && deleted.has(this.selectedPerson()!.id)) this.selectedPerson.set(null);
      if (deleted.size === ids.length) this.navigate('records');
      this.triggerToast(`${deleted.size} removed${deleted.size < ids.length ? '; some records could not be removed' : ''}`);
    });
  }

  assignFamilyMember() {
    const person = this.people().find(record => record.id === this.familyTargetId());
    if (!person) return;
    this.aiService.saveClearance(person.id, { family_tier: this.familyAccessTier() }).subscribe({
      next: () => {
        const record: PersonRecord = { ...person, status: 'Family Member', role: 'Family' };
        this.people.update(list => list.map(item => item.id === record.id ? record : item));
        if (this.selectedPerson()?.id === record.id) this.selectedPerson.set(record);
        this.navigate('records');
        this.triggerToast('Family access saved.');
      },
      error: response => this.showError(response, 'Could not save family access.'),
    });
  }

  private loadClearances(personId: string) {
    this.clearances.set([]);
    this.selectProperty(this.selectedProperty());
    this.aiService.clearances(personId).subscribe({
      next: records => {
        if (this.selectedPerson()?.id !== personId) return;
        this.clearances.set(records);
        this.selectProperty(this.selectedProperty());
      },
      error: response => this.showError(response, 'Could not load clearance.'),
    });
  }

  selectProperty(property: string) {
    this.selectedProperty.set(property);
    this.selectedZones.set(this.clearances().find(item => item.property_name === property)?.zones ?? []);
  }

  toggleZone(zone: string) {
    this.selectedZones.update(zones => zones.includes(zone) ? zones.filter(item => item !== zone) : [...zones, zone]);
  }

  grantAccess(person: PersonRecord) {
    this.aiService.saveClearance(person.id, { property_name: this.selectedProperty(), zones: this.selectedZones() }).subscribe({
      next: () => { this.navigate('person-detail'); this.triggerToast('Access clearance saved.'); },
      error: response => this.showError(response, 'Could not save clearance.'),
    });
  }

  updateMasterPassword() {
    this.aiService.changePassword(this.currentMasterPass, this.newMasterPass).subscribe({
      next: () => {
        this.currentMasterPass = '';
        this.newMasterPass = '';
        this.showMasterPasswordForm.set(false);
        this.triggerToast('Password updated.');
      },
      error: response => this.showError(response, 'Could not change the password.'),
    });
  }

  exportDossier(person: PersonRecord) {
    const password = window.prompt('Set a password for the PDF (at least 8 characters).');
    if (!password) return;
    if (password.length < 8) { this.triggerToast('Use at least 8 characters.'); return; }
    this.aiService.dossier(person.id, password).subscribe({
      next: pdf => this.download(pdf, 'sighting-report.pdf'),
      error: () => this.triggerToast('Could not generate the sighting report.'),
    });
  }

  private download(blob: Blob, filename: string) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  saveSnapshot() {
    if (this.serverFeedActive()) {
      const id = this.selectedCamera().id;
      this.aiService.cameraSnapshot(id).subscribe({
        next: photo => { this.download(photo, `snapshot-${Date.now()}.jpg`); this.auditCamera('snapshot', id); },
        error: response => this.showError(response, 'Could not take a snapshot from that camera.'),
      });
      return;
    }
    const video = this.webcamVideo?.nativeElement;
    if (!video || !video.videoWidth || !this.webcamActive()) {
      this.triggerToast('Start a video feed before taking a snapshot.');
      return;
    }
    const frame = document.createElement('canvas');
    frame.width = video.videoWidth;
    frame.height = video.videoHeight;
    frame.getContext('2d')?.drawImage(video, 0, 0);
    frame.toBlob(blob => {
      if (!blob) return;
      this.download(blob, `snapshot-${Date.now()}.jpg`);
      this.auditCamera('snapshot');
    }, 'image/jpeg', 0.95);
  }

  serverFeedUrl() {
    return this.aiService.cameraStream(this.selectedCamera().id);
  }

  private auditCamera(action: string, cameraId = this.selectedCamera().id) {
    this.aiService.cameraAction(action, cameraId).subscribe({
      error: response => this.showError(response, 'Could not save the action to the log.'),
    });
  }

  async toggleAlarm(alert?: AlertItem) {
    const camera = alert && this.cameras().find(item => item.name === alert.camera);
    const cameraId = camera ? camera.id : this.selectedCamera().id;
    if (this.alarmAudio) {
      await this.alarmAudio.close();
      this.alarmAudio = null;
      this.alarmTriggered.set(false);
      this.auditCamera('alarm-stop', this.alarmCamera);
      return;
    }
    try {
      const audio = new AudioContext();
      await audio.resume();
      const sound = audio.createOscillator();
      const volume = audio.createGain();
      sound.frequency.value = 700;
      volume.gain.value = 0.08;
      sound.connect(volume).connect(audio.destination);
      sound.start();
      this.alarmAudio = audio;
      this.alarmCamera = cameraId;
      this.alarmTriggered.set(true);
      this.auditCamera('alarm-start', cameraId);
    } catch {
      this.triggerToast('The browser could not play the local alarm.');
    }
  }

  async toggleIntercom() {
    if (this.intercomCamera) { this.stopIntercom(); return; }
    const generation = ++this.intercomGeneration;
    const camera = this.selectedCamera().id;
    const client = new LocalIntercom();
    this.intercom = client;
    this.intercomCamera = camera;
    try {
      await client.open(camera, () => { if (this.intercom === client) this.stopIntercom(); });
      if (generation !== this.intercomGeneration) { client.close(); return; }
      this.intercomActive.set(true);
      this.auditCamera('intercom-start', camera);
      this.triggerToast('Intercom connected. A second console can join this camera channel.');
    } catch {
      if (generation === this.intercomGeneration) {
        this.stopIntercom();
        this.triggerToast('Could not connect the intercom. Check microphone permission.');
      }
    }
  }

  stopIntercom() {
    if (this.intercomCamera && this.intercomActive()) this.auditCamera('intercom-stop', this.intercomCamera);
    this.intercomCamera = null;
    this.intercomGeneration++;
    this.intercom?.close();
    this.intercom = null;
    this.intercomActive.set(false);
  }

  triggerToast(msg: string, isError = false) {
    this.toastIsError.set(isError);
    this.toastMessage.set(msg);
    setTimeout(() => {
      if (this.toastMessage() === msg) this.toastMessage.set('');
    }, 4000);
  }
}
