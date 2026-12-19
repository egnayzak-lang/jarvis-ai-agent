// Procedural, genuinely 3D full-body hologram. Requires internet to load Three.js module.
import * as THREE from 'https://cdn.jsdelivr.net/npm/three@0.160.1/build/three.module.js';
const canvas=document.getElementById('hologram'), stage=document.getElementById('stage');
const renderer=new THREE.WebGLRenderer({canvas,alpha:true,antialias:true});renderer.setPixelRatio(Math.min(devicePixelRatio,2));
const scene=new THREE.Scene(),camera=new THREE.PerspectiveCamera(36,1,.1,100);camera.position.set(0,1.65,8.7);camera.lookAt(0,1.6,0);
scene.add(new THREE.HemisphereLight(0x55ddff,0x031525,2.3));const light=new THREE.PointLight(0x20bfff,55,12);light.position.set(2,4,4);scene.add(light);
const mat=new THREE.MeshPhysicalMaterial({color:0x15b9ff,metalness:.42,roughness:.23,transparent:true,opacity:.68,emissive:0x0069b9,emissiveIntensity:.75,side:THREE.DoubleSide});
const edgeMat=new THREE.MeshBasicMaterial({color:0x75eaff,wireframe:true,transparent:true,opacity:.16});
const group=new THREE.Group();scene.add(group);
function piece(geo,x,y,z,sx=1,sy=1,sz=1,parent=group){const m=new THREE.Mesh(geo,mat);m.position.set(x,y,z);m.scale.set(sx,sy,sz);parent.add(m);const w=new THREE.Mesh(geo,edgeMat);w.scale.copy(m.scale).multiplyScalar(1.012);w.position.copy(m.position);parent.add(w);return m}
const ball=new THREE.SphereGeometry(1,24,18), cyl=new THREE.CylinderGeometry(1,1,1,16);
// Stylized anatomical proportions, full body, articulated arms and head.
piece(ball,0,2.55,0,.55,.75,.31);piece(ball,0,1.68,0,.40,.48,.27);piece(cyl,0,2.08,0,.18,.27,.18);
const head=new THREE.Group();head.position.set(0,3.45,0);group.add(head);piece(ball,0,.14,0,.31,.41,.30,head);piece(ball,-.115,.18,.278,.055,.042,.024,head);piece(ball,.115,.18,.278,.055,.042,.024,head);
const arms=[];for(const sign of [-1,1]){const pivot=new THREE.Group();pivot.position.set(sign*.53,2.98,0);group.add(pivot);piece(ball,sign*.13,-.40,0,.17,.46,.19,pivot);piece(ball,sign*.18,-.91,.03,.14,.42,.15,pivot);piece(ball,sign*.18,-1.32,.06,.15,.17,.12,pivot);arms.push(pivot);piece(ball,sign*.23,.96,0,.21,.69,.22);piece(ball,sign*.25,.23,.03,.16,.67,.18);piece(ball,sign*.25,-.27,.13,.22,.13,.30)}
const floor=new THREE.Mesh(new THREE.RingGeometry(.62,.68,64),new THREE.MeshBasicMaterial({color:0x00bfff,transparent:true,opacity:.5,side:THREE.DoubleSide}));floor.rotation.x=-Math.PI/2;floor.position.y=-.39;scene.add(floor);
function resize(){const w=canvas.clientWidth,h=canvas.clientHeight;renderer.setSize(w,h,false);camera.aspect=w/Math.max(h,1);camera.updateProjectionMatrix()}new ResizeObserver(resize).observe(canvas);resize();document.getElementById('robotFallback').style.display='none';
// Independent luminous particles orbit the character in real 3D space.
const particleCount=340, pos=new Float32Array(particleCount*3);
for(let i=0;i<particleCount;i++){const angle=i*2.399963, radius=0.75+1.15*((i*37%101)/101);pos[3*i]=Math.cos(angle)*radius;pos[3*i+1]=((i*73%347)/347)*4.3-.4;pos[3*i+2]=Math.sin(angle)*radius*.55;}
const pg=new THREE.BufferGeometry();pg.setAttribute('position',new THREE.BufferAttribute(pos,3));
const pm=new THREE.PointsMaterial({color:0x37caff,size:.018,transparent:true,opacity:.75,depthWrite:false});
const particles=new THREE.Points(pg,pm);scene.add(particles);
const clock=new THREE.Clock();function tick(){requestAnimationFrame(tick);const t=clock.getElapsedTime(),listening=stage.classList.contains('listening'),speaking=stage.classList.contains('speaking');const red=listening;pm.color.setHex(red?0xff5252:0x37caff);particles.rotation.y=t*.07;mat.color.setHex(red?0xff3434:0x15b9ff);mat.emissive.setHex(red?0xaa0808:0x0069b9);edgeMat.color.setHex(red?0xff8888:0x75eaff);light.color.setHex(red?0xff2222:0x20bfff);floor.material.color.setHex(red?0xff3333:0x00bfff);group.position.y=.035*Math.sin(t*1.8);group.rotation.y=.10*Math.sin(t*.55);head.rotation.y=.11*Math.sin(t*.7);head.rotation.x=.05*Math.sin(t*.9);arms[0].rotation.x=.13*Math.sin(t*.9)+(speaking?-.24:0);arms[1].rotation.x=-.13*Math.sin(t*.9)+(speaking?-.24:0);arms[0].rotation.z=-(speaking?.23:.06)*Math.sin(t*2.4);arms[1].rotation.z=(speaking?.23:.06)*Math.sin(t*2.4);renderer.render(scene,camera)}tick();
