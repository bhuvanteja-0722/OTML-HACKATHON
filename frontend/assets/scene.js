import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

function makePageTexture(index = 0) {
  const canvas = document.createElement('canvas');
  canvas.width = 640;
  canvas.height = 860;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#e6e8d9';
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = '#233326';
  ctx.font = '700 23px monospace';
  ctx.fillText('PAPERTRAIL  /  FIELD NOTES', 52, 78);
  ctx.fillStyle = '#667854';
  ctx.fillRect(52, 102, 536, 3);
  ctx.fillStyle = '#17271b';
  ctx.font = '600 54px Georgia';
  ctx.fillText(index === 0 ? 'Evidence, connected.' : 'Research / ' + String(index + 1).padStart(2, '0'), 52, 178);
  ctx.fillStyle = '#405a40';
  ctx.font = '700 20px monospace';
  ctx.fillText('QUESTION  →  EVIDENCE  →  CITATION', 54, 222);
  ctx.fillStyle = '#74866a';
  ctx.fillRect(54, 247, 528, 2);
  ctx.fillStyle = '#29382b';
  ctx.font = '700 18px monospace';
  ctx.fillText('SEMANTIC + KEYWORD RETRIEVAL', 54, 292);
  ctx.fillStyle = '#596b55';
  ctx.font = '18px monospace';
  const widths = [460, 500, 420, 480, 350, 490, 455, 500, 390, 470, 430, 500, 360, 470];
  for (let i = 0; i < widths.length; i++) {
    const y = 335 + i * 27;
    if (i === 4 || i === 9) {
      ctx.fillStyle = '#29382b';
      ctx.font = '700 18px monospace';
      ctx.fillText(i === 4 ? 'RANK FUSION' : 'SOURCE TRACE', 54, y);
      ctx.fillStyle = '#596b55';
      ctx.font = '18px monospace';
    } else {
      ctx.fillRect(56, y, widths[(i + index) % widths.length], 3);
    }
  }
  ctx.fillStyle = '#233326';
  ctx.font = '700 17px monospace';
  ctx.fillText('01    CLAIM → SOURCE → PAGE', 54, 765);
  ctx.fillStyle = '#405a40';
  ctx.font = '15px monospace';
  ctx.fillText('LOCAL INDEX / CITATION TRACE / ' + String(index + 1).padStart(2, '0'), 54, 800);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

function roundedPaper(width, height, radius) {
  const x = -width / 2, y = -height / 2;
  const shape = new THREE.Shape();
  shape.moveTo(x + radius, y);
  shape.lineTo(x + width - radius, y); shape.quadraticCurveTo(x + width, y, x + width, y + radius);
  shape.lineTo(x + width, y + height - radius); shape.quadraticCurveTo(x + width, y + height, x + width - radius, y + height);
  shape.lineTo(x + radius, y + height); shape.quadraticCurveTo(x, y + height, x, y + height - radius);
  shape.lineTo(x, y + radius); shape.quadraticCurveTo(x, y, x + radius, y);
  const geometry = new THREE.ShapeGeometry(shape, 5);
  // ShapeGeometry emits position-based UVs; normalize them so the full page canvas is visible.
  const positions = geometry.attributes.position;
  const uvs = geometry.attributes.uv;
  for (let i = 0; i < positions.count; i++) {
    uvs.setXY(i, (positions.getX(i) - x) / width, (positions.getY(i) - y) / height);
  }
  uvs.needsUpdate = true;
  return geometry;
}

export function mountPaperScene(container) {
  if (!container) return () => {};
  try {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(34, 1, .1, 80);
    camera.position.set(0.1, 0.3, 8.1);
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.7));
    renderer.setClearColor(0x000000, 0);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;
    container.replaceChildren(renderer.domElement);

    scene.add(new THREE.AmbientLight(0xdcead4, 1.2));
    const key = new THREE.DirectionalLight(0xe7f2d5, 3.0);
    key.position.set(-3, 5, 6); key.intensity = 2.15; scene.add(key);
    const rim = new THREE.PointLight(0xc8e87a, 22, 11, 2);
    rim.position.set(2.2, 2.2, -1.5); scene.add(rim);
    const blue = new THREE.PointLight(0x75c9bb, 12, 9, 2);
    blue.position.set(-3, -1, -2); scene.add(blue);

    const root = new THREE.Group();
    scene.add(root);
    const book = new THREE.Group();
    book.rotation.set(-.19, -.32, -.16);
    root.add(book);

    const paperGeometry = roundedPaper(2.05, 2.85, .045);
    const paperMaterial = new THREE.MeshStandardMaterial({ color: 0xcbd1bb, roughness: .76, metalness: 0, side: THREE.DoubleSide });
    for (let i = 0; i < 7; i++) {
      const sheet = new THREE.Mesh(paperGeometry, paperMaterial.clone());
      sheet.material.color.setHex(i === 0 ? 0xb4c18f : 0xc6cdb5 + i * 0x020101);
      sheet.position.set(.12 + i * .011, -.1 - i * .035, -.22 - i * .026);
      sheet.rotation.z = -.075 + i * .013;
      book.add(sheet);
    }
    const coverGeometry = roundedPaper(2.16, 2.95, .06);
    const cover = new THREE.Mesh(coverGeometry, new THREE.MeshStandardMaterial({ color: 0x334738, roughness: .52, metalness: .08, side: THREE.DoubleSide }));
    cover.position.set(.11, -.11, -.44); cover.rotation.z = -.07; book.add(cover);
    const page = new THREE.Mesh(roundedPaper(2.02, 2.81, .035), new THREE.MeshStandardMaterial({ map: makePageTexture(), roughness: .86, side: THREE.DoubleSide }));
    page.position.set(.1, -.08, -.405); page.rotation.z = -.07; book.add(page);
    const spine = new THREE.Mesh(new THREE.CylinderGeometry(.055, .055, 2.85, 24), new THREE.MeshStandardMaterial({ color: 0x9cb86f, roughness: .44, metalness: .08 }));
    spine.rotation.z = Math.PI / 2; spine.position.set(-.94, -.09, -.29); book.add(spine);
    const topEdge = new THREE.Mesh(roundedPaper(2.06, 2.87, .035), new THREE.MeshStandardMaterial({ color: 0xcbd0bb, roughness: .9, side: THREE.DoubleSide }));
    topEdge.position.set(.09, -.06, -.115); topEdge.rotation.z = -.07; book.add(topEdge);
    const topPage = new THREE.Mesh(roundedPaper(2.0, 2.79, .035), new THREE.MeshStandardMaterial({ map: makePageTexture(1), roughness: .9, side: THREE.DoubleSide }));
    topPage.position.set(.08, -.04, -.105); topPage.rotation.z = -.07; book.add(topPage);

    const citationNodes = [
      new THREE.Vector3(-2.65, .98, -.15), new THREE.Vector3(2.55, 1.24, -.1),
      new THREE.Vector3(-2.8, -.75, .18), new THREE.Vector3(2.7, -.98, .28),
      new THREE.Vector3(-1.92, 1.8, -.4), new THREE.Vector3(1.92, 1.95, -.3),
      new THREE.Vector3(0, -2.05, .1), new THREE.Vector3(0, 2.35, -.35),
    ];
    const nodeGroups = [];
    const pathMaterial = new THREE.LineBasicMaterial({ color: 0x9bbb67, transparent: true, opacity: .54 });
    citationNodes.forEach((point, index) => {
      const anchor = point.clone().multiplyScalar(.82);
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([anchor, point]), pathMaterial.clone());
      line.material.opacity = index === 0 || index === 3 ? .72 : .42;
      root.add(line);
      const node = new THREE.Group(); node.position.copy(point); root.add(node);
      const size = index % 3 === 0 ? .085 : .052;
      const sphere = new THREE.Mesh(new THREE.IcosahedronGeometry(size, 2), new THREE.MeshStandardMaterial({ color: index % 3 === 0 ? 0xc8e87a : 0x91cfc1, emissive: index % 3 === 0 ? 0x6c892f : 0x275b53, emissiveIntensity: 1.35, roughness: .3, metalness: .18 }));
      node.add(sphere);
      const glow = new THREE.Mesh(new THREE.SphereGeometry(size * 2.9, 14, 10), new THREE.MeshBasicMaterial({ color: index % 3 === 0 ? 0xc8e87a : 0x8ccfbd, transparent: true, opacity: .09, depthWrite: false }));
      node.add(glow);
      nodeGroups.push({ node, phase: index * .75, base: point.clone() });
    });

    const dustGeometry = new THREE.BufferGeometry();
    const dust = new Float32Array(330 * 3);
    for (let i = 0; i < 330; i++) {
      dust[i * 3] = (Math.random() - .5) * 7.6;
      dust[i * 3 + 1] = (Math.random() - .5) * 6.3;
      dust[i * 3 + 2] = -2.4 - Math.random() * 2.5;
    }
    dustGeometry.setAttribute('position', new THREE.BufferAttribute(dust, 3));
    const starfield = new THREE.Points(dustGeometry, new THREE.PointsMaterial({ color: 0xd1e6aa, size: .018, transparent: true, opacity: .52, sizeAttenuation: true }));
    scene.add(starfield);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true; controls.dampingFactor = .045;
    controls.enablePan = false; controls.minDistance = 6; controls.maxDistance = 11;
    controls.minPolarAngle = Math.PI * .32; controls.maxPolarAngle = Math.PI * .68;
    controls.autoRotate = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    controls.autoRotateSpeed = .28; controls.target.set(0, .03, 0);
    const resetButton = document.querySelector('#scene-reset');
    const resetView = () => controls.reset();
    resetButton?.addEventListener('click', resetView);

    let width = 0, height = 0, active = true, raf = 0;
    const resize = () => {
      const rect = container.getBoundingClientRect();
      width = rect.width; height = rect.height;
      if (!width || !height) return;
      camera.aspect = width / height; camera.updateProjectionMatrix();
      renderer.setSize(width, height, false);
      renderer.render(scene, camera);
    };
    const observer = new ResizeObserver(resize); observer.observe(container); resize();
    document.addEventListener('visibilitychange', () => { active = !document.hidden; });
    const clock = new THREE.Clock();
    const animate = () => {
      raf = requestAnimationFrame(animate);
      if (!active || !width || !height) return;
      const t = clock.getElapsedTime();
      root.position.y = Math.sin(t * .65) * .04;
      book.rotation.y = -.32 + Math.sin(t * .18) * .028;
      book.rotation.x = -.19 + Math.cos(t * .21) * .012;
      nodeGroups.forEach(({ node, phase, base }) => {
        node.position.y = base.y + Math.sin(t * .9 + phase) * .035;
        node.scale.setScalar(1 + Math.max(0, Math.sin(t * 1.15 + phase)) * .08);
      });
      controls.update(); renderer.render(scene, camera);
    };
    animate();
    return () => { cancelAnimationFrame(raf); observer.disconnect(); controls.dispose(); resetButton?.removeEventListener('click', resetView); renderer.dispose(); scene.clear(); };
  } catch (error) {
    console.warn('PaperTrail 3D scene unavailable; showing the CSS illustration.', error);
    return () => {};
  }
}
