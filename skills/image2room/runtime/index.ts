import { RUNTIME_CONTRACT_VERSION } from './contract.ts';
import type { RoomDocument, RoomRuntimeHandle, RuntimeCreateOptions } from './contract.ts';
import { createRoomRuntime } from './runtime.ts';

export const contractVersion = RUNTIME_CONTRACT_VERSION;

export async function create(
  container: HTMLElement,
  room: RoomDocument,
  options?: RuntimeCreateOptions,
): Promise<RoomRuntimeHandle> {
  return createRoomRuntime(container, room, options);
}

export { createRoomRuntime };
export type { ExtendedRoomRuntimeHandle } from './runtime.ts';
