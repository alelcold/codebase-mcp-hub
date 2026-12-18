from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from codehub.config import load_config

FILES = {
    "src/net/SocketClient.ts": """
        import { EventBus } from "../core/EventBus";

        /**
         * WebSocket 連線管理：斷線重連、心跳。
         */
        export class SocketClient {
            private retry = 0;

            public connect(url: string): void {
                this.ws = new WebSocket(url);
                this.ws.onclose = () => this.reconnectWithBackoff();
            }

            // 斷線重連：指數退避
            private reconnectWithBackoff(): void {
                const delay = Math.min(30000, 1000 * 2 ** this.retry++);
                setTimeout(() => this.connect(this.url), delay);
            }
        }

        export const createSocket = (url: string) => new SocketClient();
        """,
    "src/ui/LobbyView.ts": """
        export class LobbyView {
            public showRoomList(rooms: Room[]): void {
                rooms.forEach(r => this.addItem(r));
            }
        }
        """,
    "Assets/Scripts/PlayerController.cs": """
        using UnityEngine;

        namespace Game.Player
        {
            public class PlayerController : MonoBehaviour
            {
                [SerializeField] private float moveSpeed = 5f;

                public void ApplyDamage(int amount)
                {
                    hp -= amount;
                }

                private async Task<bool> LoadAvatarAsync(string id)
                {
                    return true;
                }
            }
        }
        """,
    "tools/deploy.py": """
        import boto3


        def upload_to_s3(bucket: str, path: str) -> None:
            \"\"\"Upload build output to S3 and invalidate CloudFront.\"\"\"
            boto3.client("s3").upload_file(path, bucket, path)


        class RollbackManager:
            def rollback(self, version: str) -> None:
                pass
        """,
    "docs/README.md": """
        # 專案說明

        ## 建置流程

        使用 BuildServer 進行多平台建置，產物上傳到 S3。

        ## 回滾機制

        快速回滾到上一個版本。
        """,
    ".env": "API_SECRET=do-not-leak-me\n",
    "config/secrets.json": '{"password": "do-not-leak-me"}\n',
    "node_modules/leftpad/index.js": "module.exports = function leftpad() { /* do-not-leak-me */ }\n",
    "assets/logo.png": None,  # binary
}


def write_repo(root: Path) -> None:
    for rel, content in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            p.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00binary")
        else:
            p.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")


@pytest.fixture()
def cfg(tmp_path: Path):
    repo = tmp_path / "repos" / "demo"
    write_repo(repo)
    (tmp_path / "config.yaml").write_text(textwrap.dedent(f"""
        data_dir: {tmp_path / 'data'}
        server:
          host: 127.0.0.1
          port: 0
          tokens_file: {tmp_path / 'secrets' / 'tokens.txt'}
        repos:
          - name: demo
            path: {repo}
            description: demo repo
    """), encoding="utf-8")
    return load_config(tmp_path / "config.yaml")


@pytest.fixture()
def indexed(cfg):
    from codehub.indexer import index_all

    index_all(cfg)
    return cfg
