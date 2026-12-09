import { defineConfig } from 'vitest/config';
import { hasChatRoute } from './scripts/has-chat-route.mjs';

export default defineConfig({
	define: {
		__SERVR_HAS_CHAT__: JSON.stringify(hasChatRoute())
	},
	test: {
		include: ['tests/**/*.test.ts'],
		environment: 'node'
	}
});
