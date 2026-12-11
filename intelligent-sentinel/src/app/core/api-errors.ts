const fieldLabels: Record<string, string> = {
  body: 'Request', name: 'Full name', email: 'Email address', phone: 'Phone number',
  identity: 'Email or phone', password: 'Password', invite: 'Invitation code', code: 'Recovery code',
  current: 'Current password', file: 'File', person_id: 'Person ID', camera_id: 'Camera',
};

export function apiErrorMessages(error: unknown, fallback: string): string[] {
  if (!error || typeof error !== 'object') return [fallback];
  const response = error as { status?: number; error?: { detail?: unknown } };
  const detail = response.error?.detail;
  if (typeof detail === 'string' && detail.trim()) return [detail];
  if (Array.isArray(detail)) {
    const messages = detail.flatMap(issue => {
      if (typeof issue?.msg !== 'string') return [];
      const field = Array.isArray(issue.loc) ? issue.loc.at(-1) : null;
      const label = typeof field === 'string' ? fieldLabels[field] ?? field.replaceAll('_', ' ') : 'Request';
      const message = issue.msg.replace(/^String should /, 'Must ').replace(/^Value error, /, '');
      return [`${label}: ${message}`];
    });
    if (messages.length) return [...new Set(messages)];
  }
  if (response.status === 0) return ['Could not reach the Sentinel server. Check that it is running and reload the page.'];
  if (response.status && response.status >= 500) return ['The Sentinel server could not complete the request. Try again shortly.'];
  return [fallback];
}
