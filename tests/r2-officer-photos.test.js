import test from 'node:test';
import assert from 'node:assert/strict';
import {r2OfficerPhoto} from '../src/r2-officer-photos.js';

const url = 'https://staging.example.com/officer-photos/thumbnails/jonathan-wagley-thumbnail.webp';
const bucket = {
  async get(key) {
    assert.ok(['officer-photos/thumbnails/jonathan-wagley-thumbnail.webp', 'officer-photos/jonathan-wagley-photo.jpg'].includes(key));
    return {body: 'webp', size: 4, httpEtag: '"portrait"'};
  }
};

test('serves only generated thumbnails from R2 on the site origin', async () => {
  const image = await r2OfficerPhoto(new Request(url), bucket);
  assert.equal(image.status, 200);
  assert.equal(image.headers.get('Content-Type'), 'image/webp');
  assert.equal(image.headers.get('Cache-Control'), 'public, max-age=86400');
  assert.equal(await image.text(), 'webp');
  const head = await r2OfficerPhoto(new Request(url, {method: 'HEAD'}), bucket);
  assert.equal(head.body, null);
  assert.equal(head.headers.get('Content-Length'), '4');
  const portrait = await r2OfficerPhoto(new Request('https://staging.example.com/officer-photos/jonathan-wagley-photo.jpg'), bucket);
  assert.equal(portrait.headers.get('Content-Type'), 'image/jpeg');
  assert.equal(await r2OfficerPhoto(new Request(url, {method: 'POST'}), bucket).then(r => r.status), 405);
  assert.equal(await r2OfficerPhoto(new Request('https://staging.example.com/officer-photos/private.jpg'), bucket), null);
  assert.equal(await r2OfficerPhoto(new Request('https://staging.example.com/officer-photos/thumbnails/../private.webp'), bucket), null);
});

test('serves gallery images through the website while keeping other media private', async () => {
  const path = '/officer-media/kadance-n-st-peter/photos/kadance-n-st-peter-the-chive-gallery-38.jpeg';
  const galleryBucket = {
    async get(key) {
      assert.equal(key, path.slice(1));
      return {body: 'jpeg', size: 4, httpEtag: '"gallery"'};
    }
  };
  const image = await r2OfficerPhoto(new Request(`https://staging.example.com${path}`), galleryBucket);
  assert.equal(image.status, 200);
  assert.equal(image.headers.get('Content-Type'), 'image/jpeg');
  assert.equal(await image.text(), 'jpeg');
  const head = await r2OfficerPhoto(new Request(`https://staging.example.com${path}`, {method: 'HEAD'}), galleryBucket);
  assert.equal(head.body, null);
  assert.equal(head.headers.get('Content-Length'), '4');
  assert.equal((await r2OfficerPhoto(new Request(`https://staging.example.com${path}`, {method: 'POST'}), galleryBucket)).status, 405);
  assert.equal(await r2OfficerPhoto(new Request(`https://staging.example.com${path}`), {get: async () => null}), null);
  for (const invalid of [
    '/officer-media/kadance-n-st-peter/private.jpg',
    '/officer-media/kadance-n-st-peter/photos/private/document.jpg',
    '/officer-media/kadance-n-st-peter/photos/gallery.pdf',
    '/officer-media/kadance-n-st-peter/photos/%2e%2e%2fprivate.jpg'
  ]) {
    assert.equal(await r2OfficerPhoto(new Request(`https://staging.example.com${invalid}`), galleryBucket), null);
  }
});

test('serves shared group photographs and restricts the group path', async () => {
  const path = '/officer-photos/group/afpd-four-officers-formal-uniform.png';
  const groupBucket = {async get(key) {
    assert.equal(key, path.slice(1));
    return {body: 'png', size: 3, httpEtag: '"group"'};
  }};
  const response = await r2OfficerPhoto(new Request(`https://staging.example.com${path}`), groupBucket);
  assert.equal(response.headers.get('Content-Type'), 'image/png');
  assert.equal(await response.text(), 'png');
  const head = await r2OfficerPhoto(new Request(`https://staging.example.com${path}`, {method: 'HEAD'}), groupBucket);
  assert.equal(head.body, null);
  assert.equal(head.headers.get('Content-Length'), '3');
  assert.equal((await r2OfficerPhoto(new Request(`https://staging.example.com${path}`, {method: 'POST'}), groupBucket)).status, 405);
  for (const invalid of ['/officer-photos/group/private/file.png', '/officer-photos/group/document.pdf', '/officer-photos/group/%2e%2e%2fprivate.png']) {
    assert.equal(await r2OfficerPhoto(new Request(`https://staging.example.com${invalid}`), groupBucket), null);
  }
});

test('serves the four Hager oath photographs on the site origin', async () => {
  for (let i = 1; i <= 4; i++) {
    const path = '/jacob-w-hager/photos/jacob-w-hager-ceremonial-oath-of-office-0' + i + '.jpeg';
    const bucket = {async get(key) {
      assert.equal(key, path.slice(1));
      return {body: 'jpeg', size: 4, httpEtag: '"hager"'};
    }};
    const response = await r2OfficerPhoto(new Request('https://staging.example.com' + path), bucket);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('Content-Type'), 'image/jpeg');
    assert.equal(await response.text(), 'jpeg');
    const head = await r2OfficerPhoto(new Request('https://staging.example.com' + path, {method: 'HEAD'}), bucket);
    assert.equal(head.body, null);
  }
  for (const path of ['/jacob-w-hager/photos/private.jpeg', '/jacob-w-hager/photos/jacob-w-hager-ceremonial-oath-of-office-05.jpeg']) {
    assert.equal(await r2OfficerPhoto(new Request('https://staging.example.com' + path), {get: async () => {throw new Error('Unexpected R2 read');}}), null);
  }
});


test('serves the published Choates graduation photo and résumé on the site origin', async () => {
  for (const [path, type] of [
    ['/officer-media/delton-l-choates/photos/delton-l-choates-uvu-police-academy-graduation_2026-05-14.jpg', 'image/jpeg'],
    ['/officer-media/delton-l-choates/delton-l-choates-bold-pro-resume-snapshot-2026-12-08.pdf', 'application/pdf']
  ]) {
    const bucket = {async get(key) {
      assert.equal(key, path.slice(1));
      return {body: 'file', size: 4, httpEtag: '"choates"'};
    }};
    const url = 'https://staging.example.com' + path;
    const response = await r2OfficerPhoto(new Request(url), bucket);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('Content-Type'), type);
    assert.equal(await response.text(), 'file');
    const head = await r2OfficerPhoto(new Request(url, {method: 'HEAD'}), bucket);
    assert.equal(head.body, null);
    assert.equal(head.headers.get('Content-Length'), '4');
    assert.equal((await r2OfficerPhoto(new Request(url, {method: 'POST'}), bucket)).status, 405);
  }
  assert.equal(await r2OfficerPhoto(new Request('https://staging.example.com/officer-media/delton-l-choates/unpublished.pdf'), {
    get: async () => {throw new Error('Unexpected R2 read');}
  }), null);
});
