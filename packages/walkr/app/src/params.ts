import { defineParams } from '@sveltejs/kit/params';

// The page capability of one Walkr server run: 64 lowercase hex characters (src/server.js, the page shell secret).
export const params = defineParams({
	hex64: (param: string) => (/^[0-9a-f]{64}$/.test(param) ? param : undefined)
});
