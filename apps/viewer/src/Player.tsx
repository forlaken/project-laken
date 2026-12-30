import { useKeyboardControls } from "@react-three/drei";
import { useFrame, useThree } from "@react-three/fiber";
import { CapsuleCollider, RigidBody, useRapier, type RapierCollider, type RapierRigidBody } from "@react-three/rapier";
import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import type { Mechanic, Point } from "./manifest";
import { ride } from "./mechanics";
import { GRAVITY, JUMP, type MoveInput, type MoveState, type Step } from "./sandbox";
import { heightAt, type Ground } from "./terrain";

const HEIGHT = 1.8; // same as the hero placeholder
const RADIUS = 0.35;
const WALK = 5; // metres per second
const RUN = 9;
const CAMERA_DISTANCE = 6;
const MOUSE_SPEED = 0.003;
const CARVE = 1.5; // radians per second when steering a board
const TURN_SPEED = 2; // radians per second when turning the camera with the arrow keys

/** Where the player is and which way the camera looks (yaw 0 looks toward -Z); updated every frame. */
export interface Pose {
  x: number;
  z: number;
  yaw: number;
}

/**
 * The hero: a capsule moved by Rapier's character controller (it slides along walls, climbs
 * slopes and steps), with a third-person camera that orbits it while the mouse is locked and moves
 * in front of any hill or object that would hide the player.
 */
/** Boxes for what the rider visibly uses: width, height, length, then x and y offsets, in metres. */
const GEAR: Record<string, [number, number, number, number, number][]> = {
  board: [[0.3, 0.06, 1.5, 0, -HEIGHT / 2 + 0.05]],
  skis: [[0.1, 0.04, 1.7, -0.15, -HEIGHT / 2 + 0.03], [0.1, 0.04, 1.7, 0.15, -HEIGHT / 2 + 0.03]],
  sled: [[0.6, 0.15, 1.2, 0, -HEIGHT / 2 + 0.08]],
  wings: [[2.4, 0.05, 0.6, 0, 0.3]],
};

/** The player. `board` rides the catalog board; `step` plays generated code; `gear` (the current mechanic) says what the rider carries. */
export function Player(props: { spawn: Point; ground: Ground; pose: Pose; walk?: Mechanic; board?: Mechanic; step?: Step; gear?: Mechanic }) {
  const { spawn, ground, pose, walk, board, step, gear } = props;
  const carried = GEAR[gear?.gear && gear.gear !== "none" ? gear.gear : board ? "board" : ""] ?? [];
  const body = useRef<RapierRigidBody>(null);
  const collider = useRef<RapierCollider>(null);
  const model = useRef<THREE.Group>(null);
  const view = useRef({ yaw: 0, pitch: 0.35, fall: 0, speed: 0, move: { speed: 0, yaw: 0, vy: null } as MoveState });
  // Each generated mechanic starts from a fresh state, so one mechanic's own fields never reach another's step().
  useEffect(() => {
    view.current.move = { speed: 0, yaw: view.current.yaw, vy: null };
  }, [step]);
  const [, getKeys] = useKeyboardControls();
  const camera = useThree((s) => s.camera);
  const { world, rapier } = useRapier();

  const controller = useMemo(() => {
    const c = world.createCharacterController(0.05);
    c.enableAutostep(0.5, 0.2, true);
    c.enableSnapToGround(0.5);
    c.setMaxSlopeClimbAngle((50 * Math.PI) / 180);
    return c;
  }, [world]);
  useEffect(() => () => world.removeCharacterController(controller), [world, controller]);

  /** Turns the camera: positive `yaw` turns left, positive `pitch` raises the camera to look down. */
  const turn = (yaw: number, pitch: number) => {
    const v = view.current;
    v.yaw += yaw;
    v.pitch = Math.min(1.2, Math.max(-0.2, v.pitch + pitch));
  };

  useEffect(() => {
    const look = (e: MouseEvent) => {
      if (document.pointerLockElement) turn(-e.movementX * MOUSE_SPEED, e.movementY * MOUSE_SPEED);
    };
    addEventListener("mousemove", look);
    return () => removeEventListener("mousemove", look);
  }, []);

  const start: Point = [spawn[0], heightAt(ground, spawn[0], spawn[2]) + HEIGHT / 2 + 0.5, spawn[2]];

  useFrame((_, delta) => {
    if (!body.current || !collider.current) return;
    const dt = Math.min(delta, 0.05);
    const v = view.current;
    const keys = getKeys();
    turn(
      (Number(keys.lookLeft) - Number(keys.lookRight)) * TURN_SPEED * dt,
      (Number(keys.lookDown) - Number(keys.lookUp)) * TURN_SPEED * dt,
    );

    // Move relative to the camera: forward is where the camera looks.
    if (board) turn((Number(keys.left) - Number(keys.right)) * CARVE * dt, 0); // A/D carve the board
    const sin = Math.sin(v.yaw), cos = Math.cos(v.yaw);
    let x: number, z: number;
    if (board) {
      // Riding: the board travels where the camera looks, at the speed the slope gives it.
      const p = body.current.translation();
      v.speed = ride(board, ground, p.x, p.z, v.yaw, v.speed, { push: keys.forward, brake: keys.back }, dt);
      x = -sin * v.speed * dt;
      z = -cos * v.speed * dt;
    } else if (step) {
      // A generated mechanic: its sandboxed step() sets speed, heading and climb; the camera follows the heading.
      const p = body.current.translation();
      const floor = heightAt(ground, p.x, p.z);
      const world = {
        dt,
        slope: floor - heightAt(ground, p.x - sin, p.z - cos),
        grounded: controller.computedGrounded(),
        height: p.y - HEIGHT / 2 - floor,
      };
      try {
        v.move = step({ ...v.move, yaw: v.yaw }, keys as unknown as MoveInput, world);
      } catch {
        v.move = { ...v.move, speed: 0, vy: null }; // a failing step stops the player instead of breaking the game
      }
      v.yaw = v.move.yaw;
      x = -Math.sin(v.yaw) * v.move.speed * dt;
      z = -Math.cos(v.yaw) * v.move.speed * dt;
    } else {
      // Walking: move relative to the camera.
      const f = Number(keys.forward) - Number(keys.back);
      const r = Number(keys.right) - Number(keys.left);
      x = -sin * f + cos * r;
      z = -cos * f - sin * r;
      const speed = ((keys.run ? RUN : WALK) * (walk?.speed ?? 1) * dt) / (Math.hypot(x, z) || 1);
      x *= speed;
      z *= speed;
      v.speed = 0;
    }

    const grounded = controller.computedGrounded();
    v.fall = grounded ? (keys.jump ? JUMP * Math.sqrt(walk?.jump ?? 1) : -1) : v.fall + GRAVITY * dt; // height grows with speed squared
    if (step && v.move.vy != null) v.fall = v.move.vy;
    controller.computeColliderMovement(collider.current, { x, y: v.fall * dt, z });
    const move = controller.computedMovement();
    // A board that hits something (moves under half as far as asked) loses the speed it couldn't use.
    const moved = Math.hypot(move.x, move.z);
    if (board && moved < Math.hypot(x, z) / 2) v.speed = moved / dt;
    const p = body.current.translation();
    let next = { x: p.x + move.x, y: p.y + move.y, z: p.z + move.z };
    if (next.y < Math.min(-100, heightAt(ground, next.x, next.z) - 100)) next = { x: start[0], y: start[1], z: start[2] }; // fell off the world
    body.current.setNextKinematicTranslation(next);
    Object.assign(pose, { x: next.x, z: next.z, yaw: v.yaw });
    if (model.current && (x || z)) model.current.rotation.y = Math.atan2(x, z);

    // Third-person camera behind the player, pulled in front of whatever collider blocks the view.
    const target = new THREE.Vector3(next.x, next.y + 1, next.z);
    const back = new THREE.Vector3(sin * Math.cos(v.pitch), Math.sin(v.pitch), cos * Math.cos(v.pitch));
    const hit = world.castRay(new rapier.Ray(target, back), CAMERA_DISTANCE, true, undefined, undefined, collider.current);
    const reach = hit ? Math.max(hit.timeOfImpact - 0.3, hit.timeOfImpact / 2) : CAMERA_DISTANCE;
    camera.position.copy(target).addScaledVector(back, reach);
    camera.lookAt(target);
  });

  return (
    <RigidBody ref={body} type="kinematicPosition" colliders={false} position={start}>
      <CapsuleCollider ref={collider} args={[HEIGHT / 2 - RADIUS, RADIUS]} />
      <group ref={model} rotation={[0, Math.PI, 0]}>
        <mesh>
          <capsuleGeometry args={[RADIUS, HEIGHT - 2 * RADIUS]} />
          <meshStandardMaterial color="#3b82f6" />
        </mesh>
        {carried.map(([w, h, l, x, y], i) => (
          <mesh key={i} position={[x, y, gear?.gear === "wings" ? -RADIUS : 0]}>
            <boxGeometry args={[w, h, l]} />
            <meshStandardMaterial color={gear?.gear_colour ?? "#ef4444"} />
          </mesh>
        ))}
        <mesh position={[0, 0.5, RADIUS]}>
          <boxGeometry args={[0.2, 0.15, 0.2]} />
          <meshStandardMaterial color="#1e3a8a" />
        </mesh>
      </group>
    </RigidBody>
  );
}
