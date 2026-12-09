// Bridge from Effect Schema 4.2.1 to the plain decoder of http.ts. Only route modules import this file.
import { Schema } from 'effect';

export const decoder = <S extends Schema.Codec<any, any, never, never>>(schema: S) =>
	Schema.decodeUnknownSync(schema);
