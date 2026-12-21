// A book as the shared code reads and writes it (rows.ts in @lifeboard/api-client).
import {
  createApiClient,
  type LibraryItemIn,
  type LibraryItemOut,
  type RowKind,
  unwrap,
} from "@lifeboard/api-client";
import { toInput } from "./lib";

// Created per call so the current global fetch is used.
export const api = () => createApiClient(window.location.origin);

/** A queued body as the item the server will make of it. */
function fromBody(
  id: string,
  body: LibraryItemIn,
  known?: LibraryItemOut,
): LibraryItemOut {
  return {
    id,
    kind: body.kind,
    status: body.status,
    title: body.title ?? null,
    subtitle: body.subtitle ?? null,
    title_yomi: body.title_yomi ?? null,
    series: body.series ?? null,
    series_index: body.series_index ?? null,
    edition: body.edition ?? null,
    creators: body.creators,
    isbn13: body.isbn13 ?? null,
    // A body queued before these columns existed leaves a stored row's alone, as the server does.
    franchise: body.franchise ?? known?.franchise ?? null,
    jan: body.jan ?? known?.jan ?? null,
    quantity: body.quantity ?? known?.quantity ?? 1,
    price_paid: body.price_paid ?? known?.price_paid ?? null,
    shop: body.shop ?? known?.shop ?? null,
    release: body.release ?? known?.release ?? null,
    attrs: body.attrs,
    location: body.location ?? null,
    lent_to: body.lent_to ?? null,
    notes: body.notes ?? null,
    acquired_at: body.acquired_at ?? null,
    collection_ids: body.collection_ids,
    created_at: body.created_at,
    updated_at: body.updated_at,
    deleted_at: body.deleted_at ?? null,
    lent_at: known?.lent_at ?? null,
    metadata: known?.metadata ?? null,
    metadata_source: known?.metadata_source ?? null,
    metadata_fetched_at: known?.metadata_fetched_at ?? null,
    metadata_pending: known?.metadata_pending ?? false,
    received_at: known?.received_at ?? body.updated_at,
  };
}

const getItem = async (id: string, signal?: AbortSignal) =>
  unwrap(
    await api().GET("/api/library/items/{item_id}", {
      params: { path: { item_id: id } },
      signal,
    }),
  );

const putItem = async (id: string, body: LibraryItemIn, signal: AbortSignal) =>
  unwrap(
    await api().PUT("/api/library/items/{item_id}", {
      params: { path: { item_id: id } },
      body,
      signal,
    }),
  );

export const ITEMS: RowKind<
  LibraryItemOut,
  Omit<LibraryItemIn, "updated_at">
> = {
  plugin: "library",
  kind: "items", // the server's SyncHandler kind
  get: getItem,
  put: putItem,
  fieldsOf: toInput,
  toRow: fromBody,
  label: (item) => item.title || undefined,
};
