import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

function makeResearchTexture(page = 0) {
  const canvas = document.createElement('canvas');
  canvas.width = 900;
  canvas.height = 1200;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#fffdf9';
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  const ink = '#26394d';
  const muted = '#68798a';
  const rule = '#a9bad9';
  ctx.fillStyle = muted;
  ctx.font = '600 21px monospace';
  ctx.fillText('PAPERTRAIL  /  RESEARCH SYSTEMS', 80, 84);
  ctx.fillText(page ? 'METHOD NOTE  /  02' : 'RESEARCH BRIEF  /  01', 80, 118);
  ctx.fillRect(80, 145, 740, 3);
  ctx.fillStyle = ink;
  ctx.font = '600 56px Georgia';
  ctx.fillText(page ? 'How PaperTrail works' : 'Evidence-first research', 80, 225);
  ctx.fillStyle = muted;
  ctx.font = '20px monospace';
  ctx.fillText('QUESTION  →  PASSAGE  →  CITED ANSWER', 82, 270);
  ctx.fillRect(82, 298, 736, 2);

  const sections = page ? [
    ['01  ROUTE THE QUESTION', 'Gemini selects corpus search, a named section, or arXiv.'],
    ['02  RETRIEVE BOTH WAYS', 'MPNet vectors find meaning; SQLite FTS5 finds exact terms.'],
    ['03  FUSE THE RESULTS', 'Reciprocal rank fusion combines dense and keyword matches.'],
    ['04  SYNTHESIZE WITH LYZR', 'Answers use only retrieved passages and numbered citations.'],
    ['05  KEEP THE SOURCE', 'Each claim points to its paper, section, page, and chunk.'],
  ] : [
    ['ABSTRACT', 'PaperTrail searches research files and returns answers tied to source passages.'],
    ['01  HYBRID RETRIEVAL', 'Semantic vector search + exact keyword search, fused with RRF.'],
    ['02  AGENT ROUTING', 'Gemini chooses a local search, paper section, or recent arXiv work.'],
    ['03  EVIDENCE COVERAGE', 'Comparisons check each paper and show missing support clearly.'],
    ['04  SOURCE TRACE', 'Open the cited paper, section, page, slide, or source file.'],
  ];
  const starts = page ? [365, 525, 685, 845, 1005] : [365, 525, 685, 845, 1005];
  sections.forEach(([heading, copy], index) => {
    const y = starts[index];
    ctx.fillStyle = ink;
    ctx.font = '700 21px monospace';
    ctx.fillText(heading, 82, y);
    ctx.fillStyle = muted;
    ctx.font = '19px monospace';
    const words = copy.split(' ');
    let line = '';
    let lineY = y + 38;
    for (const word of words) {
      const next = line ? `${line} ${word}` : word;
      if (ctx.measureText(next).width > 710) {
        ctx.fillText(line, 84, lineY);
        line = word;
        lineY += 29;
      } else line = next;
    }
    if (line) ctx.fillText(line, 84, lineY);
    ctx.fillStyle = rule;
    ctx.fillRect(82, y + 70, 736, 2);
  });
  ctx.fillStyle = muted;
  ctx.font = '600 17px monospace';
  ctx.fillText(page ? 'PDF · DOCX · PPTX · TXT · MD · CSV' : 'LOCAL INDEX  ·  HYBRID RAG  ·  EVIDENCE CHECKS', 82, 1155);

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 8;
  return texture;
}

function makeCurvedPageGeometry(width, height) {
  const columns = 20;
  const rows = 8;
  const positions = [];
  const uvs = [];
  const indices = [];
  for (let row = 0; row <= rows; row++) {
    const v = row / rows;
    for (let column = 0; column <= columns; column++) {
      const u = column / columns;
      const x = (u - .5) * width;
      const y = (.5 - v) * height;
      const z = .045 * Math.sin(u * Math.PI) + .018 * Math.sin(v * Math.PI);
      positions.push(x, y, z);
      uvs.push(u, 1 - v);
      if (row < rows && column < columns) {
        const a = row * (columns + 1) + column;
        const b = a + columns + 1;
        indices.push(a, b, a + 1, b, b + 1, a + 1);
      }
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  return geometry;
}

function addPaperStack(root) {
  const stack = new THREE.Group();
  root.add(stack);
  const width = 2.7;
  const height = 3.55;
  const sheetMaterial = new THREE.MeshStandardMaterial({ color: 0xd8ddca, roughness: .9 });
  for (let index = 0; index < 7; index++) {
    const sheet = new THREE.Mesh(new THREE.BoxGeometry(width, height, .035), sheetMaterial.clone());
    sheet.material.color.setHex(index % 2 ? 0xe3e5d7 : 0xd3dac6);
    sheet.position.set(-.045 + index * .012, -.025 - index * .012, -.16 - index * .035);
    sheet.rotation.z = -.025 + index * .008;
    stack.add(sheet);
  }

  const underPage = new THREE.Mesh(
    makeCurvedPageGeometry(2.57, 3.4),
    new THREE.MeshStandardMaterial({ map: makeResearchTexture(1), roughness: .9, side: THREE.DoubleSide })
  );
  underPage.position.set(0, 0, .095);
  underPage.visible = false;
  stack.add(underPage);

  const pagePivot = new THREE.Group();
  pagePivot.position.set(-1.285, 0, .16);
  stack.add(pagePivot);
  const topPage = new THREE.Mesh(
    makeCurvedPageGeometry(2.57, 3.4),
    new THREE.MeshStandardMaterial({ map: makeResearchTexture(0), roughness: .9, side: THREE.DoubleSide })
  );
  topPage.position.x = 1.285;
  pagePivot.add(topPage);
  return { underPage, pagePivot };
}

export function mountPaperScene(container) {
  if (!container) return () => {};
  try {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(32, 1, .1, 80);
    camera.position.set(.12, .32, 7.6);
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.6));
    renderer.setClearColor(0x000000, 0);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.08;
    container.replaceChildren(renderer.domElement);

    scene.add(new THREE.HemisphereLight(0xf8f4e5, 0x26352c, 2.1));
    const key = new THREE.DirectionalLight(0xfff4de, 3.1);
    key.position.set(-3, 5, 6);
    scene.add(key);
    const fill = new THREE.PointLight(0xc8e87a, 10, 9, 2);
    fill.position.set(3, 1, -1);
    scene.add(fill);

    const root = new THREE.Group();
    root.rotation.set(-.07, -.12, -.035);
    scene.add(root);
    const { underPage, pagePivot } = addPaperStack(root);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = .055;
    controls.enablePan = false;
    controls.minDistance = 4.1;
    controls.maxDistance = 10;
    controls.minPolarAngle = Math.PI * .18;
    controls.maxPolarAngle = Math.PI * .82;
    controls.autoRotate = false;
    controls.target.set(0, 0, 0);
    controls.update();

    const resetButton = document.querySelector('#scene-reset');
    const inspectButton = document.querySelector('#scene-inspect');
    let inside = false;
    let turnTarget = 0;
    const resetView = () => {
      controls.reset();
      inside = false;
      turnTarget = 0;
      pagePivot.visible = true;
      underPage.visible = false;
      if (inspectButton) {
        inspectButton.innerHTML = 'View inside <span aria-hidden="true">↗</span>';
        inspectButton.setAttribute('aria-pressed', 'false');
      }
    };
    const inspectPages = () => {
      inside = !inside;
      turnTarget = inside ? -Math.PI / 2 : 0;
      inspectButton.innerHTML = inside ? 'Back to first page <span aria-hidden="true">↶</span>' : 'View inside <span aria-hidden="true">↗</span>';
      inspectButton.setAttribute('aria-pressed', String(inside));
    };
    resetButton?.addEventListener('click', resetView);
    inspectButton?.addEventListener('click', inspectPages);

    let width = 0;
    let height = 0;
    let active = true;
    let raf = 0;
    const resize = () => {
      const rect = container.getBoundingClientRect();
      width = rect.width;
      height = rect.height;
      if (!width || !height) return;
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      renderer.setSize(width, height, false);
      renderer.render(scene, camera);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(container);
    resize();
    const onVisibility = () => { active = !document.hidden; };
    document.addEventListener('visibilitychange', onVisibility);
    const clock = new THREE.Clock();
    const animate = () => {
      raf = requestAnimationFrame(animate);
      if (!active || !width || !height) return;
      const delta = clock.getDelta();
      const t = clock.elapsedTime;
      pagePivot.rotation.y = THREE.MathUtils.damp(pagePivot.rotation.y, turnTarget, 5, delta);
      const pageTurned = Math.abs(pagePivot.rotation.y) > 1.48;
      underPage.visible = pageTurned;
      pagePivot.visible = !pageTurned;
      root.position.y = .4 + Math.sin(t * .55) * .018;
      controls.update();
      renderer.render(scene, camera);
    };
    animate();
    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
      controls.dispose();
      resetButton?.removeEventListener('click', resetView);
      inspectButton?.removeEventListener('click', inspectPages);
      renderer.dispose();
      scene.traverse(object => {
        if (object.geometry) object.geometry.dispose();
        if (object.material) {
          const materials = Array.isArray(object.material) ? object.material : [object.material];
          materials.forEach(material => {
            material.map?.dispose();
            material.dispose();
          });
        }
      });
      scene.clear();
    };
  } catch (error) {
    console.warn('PaperTrail 3D scene unavailable; showing the CSS paper illustration.', error);
    return () => {};
  }
}
