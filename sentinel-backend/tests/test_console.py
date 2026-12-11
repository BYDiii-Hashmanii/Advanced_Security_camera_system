import base64
import json
import os
import unittest
import uuid
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import cbor2
import cv2
import numpy as np
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from dotenv import dotenv_values
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema
from webauthn.helpers import bytes_to_base64url as encode


class ConsoleIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = dotenv_values(Path(__file__).resolve().parents[1] / '.env')
        url = make_url(os.getenv('DATABASE_URL') or config['DATABASE_URL'])
        cls.schema = 'sentinel_test_' + uuid.uuid4().hex
        cls.db = create_engine(url)
        with cls.db.begin() as connection:
            connection.execute(CreateSchema(cls.schema))
        cls.addClassCleanup(cls.remove_schema)
        test_url = url.update_query_dict({'options': f'-csearch_path={cls.schema}'})
        cls.environment = patch.dict(os.environ, DATABASE_URL=test_url.render_as_string(hide_password=False))
        cls.environment.start()
        cls.addClassCleanup(cls.environment.stop)
        from sentinel.app import app
        cls.app = app

    @classmethod
    def remove_schema(cls):
        with cls.db.begin() as connection:
            connection.execute(DropSchema(cls.schema, cascade=True))
        cls.db.dispose()

    def assert_ok(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_admin_workflows_and_recipient_isolation(self):
        from sentinel.api.surveillance import record_detections
        from sentinel.monitor import CameraMonitor, DetectionWindow

        with (TestClient(self.app, base_url='http://localhost', client=('127.0.0.1', 5000)) as admin,
              TestClient(self.app, base_url='http://localhost', client=('127.0.0.1', 5001)) as recipient):
            self.assertEqual(admin.get('/api/people').status_code, 401)
            self.assertTrue(self.assert_ok(admin.get('/api/account/setup'))['needs_admin'])
            rejected = admin.post('/api/account/signup', json={
                'name': 'Test Admin', 'email': 'admin@example.test', 'password': 'unique1',
            })
            self.assertEqual(rejected.status_code, 422)
            self.assertEqual(rejected.json()['detail'][0]['loc'], ['body', 'password'])
            self.assertNotIn('unique1', rejected.text)
            self.assertNotIn('input', rejected.json()['detail'][0])
            signup = self.assert_ok(admin.post('/api/account/signup', json={
                'name': 'Test Admin', 'email': 'admin@example.test', 'password': 'test-admin-password',
            }))
            self.assertEqual(signup['account']['role'], 'admin')
            token = self.assert_ok(admin.post('/api/account/invite', json={'recipient': 'Brother'}))['invite']
            self.assertEqual(recipient.post('/api/account/signup', json={
                'name': 'No Invite', 'email': 'noinvite@example.test', 'password': 'test-recipient-password',
            }).status_code, 403)
            signed_recipient = self.assert_ok(recipient.post('/api/account/signup', json={
                'name': 'Recipient Profile', 'email': 'brother@example.test', 'password': 'test-recipient-password', 'invite': token,
            }))
            self.assertEqual(signed_recipient['account']['role'], 'recipient')
            self.assertEqual(recipient.get('/api/overview').status_code, 403)
            self.assertEqual(recipient.get('/api/people').status_code, 403)
            with self.assertRaises(WebSocketDisconnect), recipient.websocket_connect('ws://localhost/ws/surveillance'):
                self.fail('A recipient opened the surveillance socket')
            camera = self.assert_ok(admin.post('/api/cameras', json={'name': 'Front Gate', 'zone': 'Outside'}))
            person = self.assert_ok(admin.post('/api/enroll', data={
                'name': 'Milk delivery person', 'person_id': 'visitor-1', 'status': 'Known But Restricted',
                'alert_recipient': 'recipient profile',
            }))
            self.assertEqual(person['alertRecipient'], 'Brother')
            rebound = self.assert_ok(admin.post('/api/enroll', data={
                'name': person['name'], 'person_id': person['id'], 'status': person['status'],
                'alert_recipient': 'BROTHER@EXAMPLE.TEST', 'replace_recipient': 'true',
            }))
            self.assertEqual(rebound['alertRecipient'], 'Brother')
            self.assert_ok(admin.post('/api/alert-rules', json={
                'person_id': person['id'], 'camera_id': camera['id'], 'recipient': 'brother',
            }))
            known = {'personId': person['id'], 'label': person['name'], 'status': person['status'], 'distance': 0.15}
            with patch('sentinel.api.surveillance.analyze_frame_sync', return_value=[known]):
                with admin.websocket_connect('ws://localhost/ws/surveillance') as stream:
                    for _ in range(3):
                        stream.send_json({'frame': 'synthetic', 'camera_id': camera['id']})
                        self.assertEqual(stream.receive_json()['detections'][0]['personId'], person['id'])
            record_detections([known], camera['id'])
            with (patch('sentinel.api.surveillance.analyze_frame_sync', return_value=[known]),
                  patch('sentinel.api.surveillance.record_browser_detections', side_effect=RuntimeError('test storage failure')),
                  self.assertLogs('sentinel.api.surveillance', 'ERROR')):
                with admin.websocket_connect('ws://localhost/ws/surveillance') as stream:
                    for _ in range(2):
                        stream.send_json({'frame': 'synthetic', 'camera_id': camera['id']})
                        result = stream.receive_json()
                    self.assertEqual(result['detections'][0]['personId'], person['id'])
                    self.assertIn('sightings could not be saved', result['warning'])
            self.assert_ok(admin.post('/api/alerts', json={
                'title': 'Other private alert', 'camera': camera['name'], 'description': 'Other recipient only',
                'recipient': 'Other',
            }))
            alerts = self.assert_ok(recipient.get('/api/alerts'))
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]['recipient'], 'Brother')
            self.assert_ok(recipient.post('/api/alerts/mark-read'))
            self.assertFalse(self.assert_ok(recipient.get('/api/alerts'))[0]['unread'])
            admin_alert = next(item for item in self.assert_ok(admin.get('/api/alerts')) if item['id'] == alerts[0]['id'])
            self.assertTrue(admin_alert['unread'])
            self.assert_ok(recipient.delete('/api/alerts/' + alerts[0]['id']))
            self.assertEqual(self.assert_ok(recipient.get('/api/alerts')), [])
            unknown_face = {'personId': None, 'label': 'Unknown person', 'status': 'Unknown', 'distance': None,
                            'box': {'x': 25, 'y': 20, 'w': 45, 'h': 50}}
            image = np.zeros((200, 280, 3), dtype=np.uint8)
            image[20:70, 25:70] = (30, 120, 200)
            encoded = cv2.imencode('.jpg', image)[1].tobytes()
            frame = 'data:image/jpeg;base64,' + base64.b64encode(encoded).decode()
            with patch('sentinel.api.surveillance.analyze_frame_sync', return_value=[unknown_face]):
                with admin.websocket_connect('ws://localhost/ws/surveillance') as stream:
                    for _ in range(2):
                        stream.send_json({'frame': frame, 'camera_id': camera['id']})
                        self.assertNotIn('thumbnail', stream.receive_json()['detections'][0])
            self.assertEqual(self.assert_ok(admin.get('/api/overview'))['unknown'], 1)
            unknown = self.assert_ok(admin.get('/api/sightings/unknown'))[0]
            photo = admin.get(unknown['thumbnailUrl'])
            self.assertEqual(photo.status_code, 200)
            self.assertEqual(photo.headers['content-type'], 'image/jpeg')
            decoded = cv2.imdecode(np.frombuffer(photo.content, dtype=np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(decoded.shape[:2], (66, 61))
            self.assertEqual(recipient.get(unknown['thumbnailUrl']).status_code, 403)
            self.assert_ok(admin.post(f"/api/sightings/{unknown['id']}/review", json={'person_id': person['id']}))
            self.assertEqual(self.assert_ok(admin.get('/api/overview'))['unknown'], 0)
            self.assertEqual(len(self.assert_ok(admin.get('/api/people/visitor-1/sightings'))), 3)
            record_detections([unknown_face], camera['id'])
            legacy = self.assert_ok(admin.get('/api/sightings/unknown'))[0]
            self.assertIsNone(legacy['thumbnailUrl'])
            monitor = CameraMonitor(camera_id=1, index=0)
            window = DetectionWindow()
            with patch('sentinel.monitor.analyze_image', return_value=[unknown_face]):
                monitor.process(image, camera['id'], window)
                monitor.process(image, camera['id'], window)
            rows = self.assert_ok(admin.get('/api/sightings/unknown'))
            server_sighting = next(row for row in rows if row['id'] != legacy['id'])
            self.assertEqual(admin.get(server_sighting['thumbnailUrl']).status_code, 200)
            self.assert_ok(admin.put('/api/people/visitor-1/clearance', json={
                'property_name': 'Home Villa', 'zones': [], 'family_tier': 'Silent Entry',
            }))
            self.assertEqual(self.assert_ok(admin.get('/api/people/visitor-1/clearance'))[0]['family_tier'], 'Silent Entry')
            self.assertEqual(self.assert_ok(admin.get('/api/people'))[0]['status'], 'Family Member')
            report = admin.post('/api/people/visitor-1/dossier', json={'password': 'report-test-password'})
            self.assertEqual(report.status_code, 200, report.text if report.status_code != 200 else '')
            self.assertIn(b'/Encrypt', report.content)
            intercom_url = 'ws://localhost/ws/intercom/Webcam'
            with admin.websocket_connect(intercom_url) as first, admin.websocket_connect(intercom_url) as second:
                audio = (48000).to_bytes(4, 'big') + bytes(4096)
                first.send_bytes(audio)
                self.assertEqual(second.receive_bytes(), audio)
            self.register_passkey_and_sign_in(admin)
            self.assert_ok(admin.post('/api/account/logout'))
            self.assertEqual(admin.get('/api/overview').status_code, 401)
            recovery = self.assert_ok(admin.post('/api/account/recover', json={
                'identity': 'admin@example.test', 'code': signup['recovery_code'], 'password': 'replacement-password',
            }))
            self.assertNotEqual(signup['recovery_code'], recovery['recovery_code'])
            self.assertEqual(admin.post('/api/account/login', json={
                'identity': 'admin@example.test', 'password': 'test-admin-password',
            }).status_code, 401)
            self.assertEqual(self.assert_ok(admin.post('/api/account/login', json={
                'identity': 'admin@example.test', 'password': 'replacement-password',
            }))['role'], 'admin')

    def register_passkey_and_sign_in(self, browser):
        key = ec.generate_private_key(ec.SECP256R1())
        coordinates = key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: coordinates.x.to_bytes(32, 'big'),
                            -3: coordinates.y.to_bytes(32, 'big')})
        credential_id = uuid.uuid4().bytes
        credential = {'id': encode(credential_id), 'rawId': encode(credential_id), 'type': 'public-key'}
        domain_hash = sha256(b'localhost').digest()

        def client_data(kind, request):
            return json.dumps({'type': kind, 'challenge': request['options']['challenge'],
                               'origin': 'http://localhost', 'crossOrigin': False}).encode()

        creation = self.assert_ok(browser.post('/api/passkeys/register/options'))
        registration_data = (domain_hash + bytes([0x45]) + bytes(4) + bytes(16)
                             + len(credential_id).to_bytes(2, 'big') + credential_id + cose)
        attestation = cbor2.dumps({'fmt': 'none', 'authData': registration_data, 'attStmt': {}})
        registration = dict(credential, response={
            'clientDataJSON': encode(client_data('webauthn.create', creation)), 'attestationObject': encode(attestation),
        })
        self.assert_ok(browser.post('/api/passkeys/register/verify', json={
            'request_id': creation['request_id'], 'credential': registration,
        }))
        self.assert_ok(browser.post('/api/account/logout'))
        request = self.assert_ok(browser.post('/api/passkeys/login/options'))
        data = client_data('webauthn.get', request)
        signed = domain_hash + bytes([0x05]) + (1).to_bytes(4, 'big')
        assertion = dict(credential, response={
            'clientDataJSON': encode(data), 'authenticatorData': encode(signed),
            'signature': encode(key.sign(signed + sha256(data).digest(), ec.ECDSA(hashes.SHA256()))),
        })
        payload = {'request_id': request['request_id'], 'credential': assertion}
        self.assertEqual(self.assert_ok(browser.post('/api/passkeys/login/verify', json=payload))['role'], 'admin')
        self.assertEqual(browser.post('/api/passkeys/login/verify', json=payload).status_code, 400)


if __name__ == '__main__':
    unittest.main()
