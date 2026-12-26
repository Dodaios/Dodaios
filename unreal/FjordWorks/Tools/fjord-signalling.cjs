'use strict';

const http = require('node:http');
const path = require('node:path');
const os = require('node:os');
const fs = require('node:fs');
const { spawn } = require('node:child_process');
const { createRequire } = require('node:module');

const loopback = '127.0.0.1';
const streamerPort = 8888;
const playerPort = 8889;
const signallingPackage = '@epicgames-ps/lib-pixelstreamingsignalling-ue5.7';

function allowedOrigins(origin) {
    const url = new URL(origin);
    if (!['http:', 'https:'].includes(url.protocol) || !['localhost', loopback].includes(url.hostname)
        || url.origin !== origin || url.username || url.password) {
        throw new Error('PlayerOrigin must be an exact local HTTP(S) origin with no path.');
    }
    const aliases = new Set([url.origin]);
    url.hostname = url.hostname === loopback ? 'localhost' : loopback;
    aliases.add(url.origin);
    return aliases;
}

async function listen(port) {
    const server = http.createServer((_req, res) => {
        res.writeHead(404);
        res.end();
    });
    await new Promise((resolve, reject) => {
        server.once('error', reject);
        server.listen({ host: loopback, port, exclusive: true }, resolve);
    });
    return server;
}

// The UE5.7 Wilbur CLI cannot set the player's bind address. Hand Epic's
// signalling library two already-bound local HTTP servers instead.
async function startSignalling(packageRoot, playerOrigin) {
    const origins = allowedOrigins(playerOrigin);
    const localRequire = createRequire(path.join(path.resolve(packageRoot), 'package.json'));
    const { SignallingServer, InitLogging } = localRequire(signallingPackage);
    InitLogging({ logDir: path.join(os.tmpdir(), 'dodaios-fjord-signalling'), logLevelFile: 'error',
        logLevelConsole: 'warn', logMaxSize: '1m', logMaxFiles: 2 });
    const streamer = await listen(streamerPort);
    let player;
    try {
        player = await listen(playerPort);
        new SignallingServer({
            streamerPort, playerPort,
            peerOptions: { iceServers: [] },
            streamerWsOptions: {
                server: streamer, port: undefined,
                // The native 5.9 client omits the signalling port from its Origin.
                verifyClient: ({ req }) => !req.headers.origin || req.headers.origin === 'http://127.0.0.1' ||
                    req.headers.origin === 'http://127.0.0.1:8888',
            },
            httpServer: player,
            playerWsOptions: {
                verifyClient: ({ req }) => origins.has(req.headers.origin),
            },
        });
        return { streamer, player };
    } catch (error) {
        streamer.close();
        player?.close();
        throw error;
    }
}

async function run() {
    const [packageRoot, origin, executable, ...engineArgs] = process.argv.slice(2);
    if (!fs.statSync(executable).isFile()) throw new Error('Engine executable is missing.');
    await startSignalling(packageRoot, origin);
    const game = spawn(executable, engineArgs, { windowsHide: true, stdio: 'inherit' });
    const stop = () => { if (!game.killed) game.kill(); };
    process.once('SIGINT', stop);
    process.once('SIGTERM', stop);
    process.once('exit', stop);
    game.once('error', error => { console.error(error.message); process.exit(1); });
    game.once('exit', (code, signal) => process.exit(code ?? (signal ? 1 : 0)));
    console.info('Fjord player signalling is listening on ws://127.0.0.1:8889. Press Ctrl+C to stop the session.');
}

module.exports = { startSignalling };
if (require.main === module) run().catch(error => { console.error(error.message); process.exit(1); });
