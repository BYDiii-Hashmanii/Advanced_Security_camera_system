export interface PersonRecord {
  id: string;
  name: string;
  role: 'Staff' | 'Visitor' | 'Family' | 'Driver';
  status: 'Known' | 'Unknown' | 'Family Member' | 'Known But Restricted';
  dateLabel: string;
  createdAt: string;
  department: string;
  avatar: string | null;
  phone?: string | null;
  alertRecipient?: string | null;
}

export interface CameraFeed {
  id: string;
  name: string;
  location: 'Home' | 'Office';
  zone: string;
  resolution: string;
  status: string;
  online: boolean;
  deviceId?: string | null;
  serverCamera?: boolean;
  detectedSubject?: string;
  confidence?: string;
}

export interface AlertItem {
  id: string;
  severity: 'critical' | 'warning' | 'info';
  title: string;
  time: string;
  camera: string;
  description: string;
  confidence?: string;
  zone?: string;
  unread: boolean;
  recipient?: string;
}

export interface Account {
  id: string;
  name: string;
  email: string;
  role: 'admin' | 'recipient';
  avatar: string | null;
}

export interface Sighting {
  id: number;
  personId: string | null;
  time: string;
  camera: string;
  cameraId: string | null;
  label: string;
  status: string;
  distance: number | null;
  thumbnailUrl?: string | null;
}

export interface Overview {
  total: number;
  known: number;
  unknown: number;
  restricted: number;
}

export interface Clearance {
  property_name: string;
  zones: string[];
  family_tier: string | null;
}
