import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { of, throwError } from 'rxjs';
import { App } from './app';
import { SentinelAiService } from './core/sentinel-api.service';

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [{ provide: SentinelAiService, useValue: {
        wsConnected: signal(false), setup: () => of({ needs_admin: true }),
        account: () => throwError(() => ({ status: 401 })),
        signup: () => throwError(() => ({ status: 422, error: { detail: [
          { loc: ['body', 'phone'], msg: 'String should have at most 40 characters' },
        ] } })),
        getAlerts: () => of([]), overview: () => of({ total: 3, known: 2, unknown: 4, restricted: 1 }),
        disconnectSocket: () => {},
      } }],
    })
      .compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(App);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it('should render title', async () => {
    const fixture = TestBed.createComponent(App);
    await fixture.whenStable();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('h1')?.textContent).toContain('Intelligent Security Guard');
  });

  it('explains signup validation errors on the form', () => {
    const fixture = TestBed.createComponent(App);
    const app = fixture.componentInstance;
    app.navigate('signup');
    app.signupName = 'Test Person';
    app.signupEmail = 'person@example.test';
    app.signupConsent = true;
    app.signupPassword = app.signupConfirm = 'short';
    app.registerAccount();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain('at least 10 characters');
    app.signupPassword = app.signupConfirm = 'longer-password';
    app.registerAccount();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain('Phone number: Must have at most 40 characters');
    expect(app.signupPending()).toBe(false);
  });

  it('renders server totals on the administrator dashboard', () => {
    const fixture = TestBed.createComponent(App);
    fixture.componentInstance.account.set({ id: 'test', email: 'admin@example.test', name: 'Admin', role: 'admin', avatar: null });
    fixture.componentInstance.navigate('dashboard');
    fixture.detectChanges();
    const totals = [...fixture.nativeElement.querySelectorAll('main .text-3xl')].map(element =>
      (element as HTMLElement).textContent?.trim());
    expect(totals).toEqual(['3', '2', '4', '1']);
  });

  it('keeps recipient navigation in the private alert inbox', () => {
    const fixture = TestBed.createComponent(App);
    const app = fixture.componentInstance;
    app.account.set({ id: 'test', email: 'recipient@example.test', name: 'Recipient', role: 'recipient', avatar: null });
    app.navigate('notifications');
    app.navigate('records');
    fixture.detectChanges();
    expect(app.activeScreen()).toBe('notifications');
    expect(fixture.nativeElement.querySelector('nav').textContent).not.toContain('User Directory');
  });
});
