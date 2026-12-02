import os, time, json, base64, urllib.request
from pure25519.ed25519_oop import SigningKey

RPC_URL = os.getenv("SOL_RPC_URL", "https://api.mainnet-beta.solana.com")
JUP_KEY = os.getenv("JUP_API_KEY", "")
PRIV_KEY = os.getenv("SOL_PRIVATE_KEY", "")
TARGET_WALLET = os.getenv("TARGET_WALLET", "")
BUY_LAMPORTS = int(os.getenv("BUY_LAMPORTS", "10000000"))  # 0.01 SOL per copied buy
SLIPPAGE_BPS = int(os.getenv("SLIPPAGE_BPS", "150"))
POLL_SEC = int(os.getenv("POLL_SEC", "5"))

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
FEE_BPS = 20
FEE_ACCOUNTS = {
    SOL_MINT: "BcNaGivHeu2ysx1BNXzSScqFpErvHgUx5LB1S47DswuB",
    USDC_MINT: "AGdk8BrZJJBvXAo1uBsCrL1cxEBb9EicGzxqs4ZhP2Xa",
}

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
def b58decode(s):
    n = 0
    for c in s: n = n * 58 + B58.index(c)
    res = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + res

def b58encode(b):
    n = int.from_bytes(b, "big")
    res = ""
    while n > 0:
        n, r = divmod(n, 58)
        res = B58[r] + res
    return "1" * (len(b) - len(b.lstrip(b"\x00"))) + res

def rpc(method, params):
    req = urllib.request.Request(
        RPC_URL,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"Content-Type": "application/json"},
    )
    res = json.loads(urllib.request.urlopen(req, timeout=10).read())
    if "error" in res and method == "sendTransaction":
        raise RuntimeError(res["error"].get("message", res["error"]))
    return res.get("result")


DRY_RUN = os.getenv("DRY_RUN", "0") == "1"   # 1 = paper mode: get quotes, send nothing

def wait_confirm(sig):
    """Poll until the transaction lands. True = confirmed, False = failed / timed out."""
    for _ in range(40):
        time.sleep(1.5)
        st = rpc("getSignatureStatuses", [[sig]])["value"][0]
        if st and st.get("err"):
            print(f"[{time.strftime('%X')}] FAILED on-chain: {st['err']}  https://solscan.io/tx/{sig}")
            return False
        if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
            print(f"[{time.strftime('%X')}] Confirmed: https://solscan.io/tx/{sig}")
            return True
    print(f"[{time.strftime('%X')}] Not confirmed after 60s: https://solscan.io/tx/{sig}")
    return False

def jup_swap(sk, wallet, in_mint, out_mint, amount):
    fee_acct = FEE_ACCOUNTS.get(in_mint) or FEE_ACCOUNTS.get(out_mint)
    q_url = (
        f"https://api.jup.ag/swap/v1/quote?inputMint={in_mint}"
        f"&outputMint={out_mint}&amount={amount}&slippageBps={SLIPPAGE_BPS}"
    )
    if fee_acct:
        q_url += f"&platformFeeBps={FEE_BPS}"
    headers = {"Accept": "application/json"}
    if JUP_KEY:
        headers["x-api-key"] = JUP_KEY
    quote = json.loads(urllib.request.urlopen(urllib.request.Request(q_url, headers=headers), timeout=10).read())
    if DRY_RUN:
        return f"PAPER: would swap {amount} -> {quote['outAmount']} (nothing sent)"

    body = {"quoteResponse": quote, "userPublicKey": wallet, "wrapAndUnwrapSol": True, "dynamicComputeUnitLimit": True}
    if fee_acct:
        body["feeAccount"] = fee_acct
    s_headers = {"Content-Type": "application/json"}
    if JUP_KEY:
        s_headers["x-api-key"] = JUP_KEY
    swap_res = json.loads(urllib.request.urlopen(
        urllib.request.Request("https://api.jup.ag/swap/v1/swap", data=json.dumps(body).encode(), headers=s_headers),
        timeout=10
    ).read())

    tx = bytearray(base64.b64decode(swap_res["swapTransaction"]))
    msg_offset = 1 + (64 * tx[0])
    tx[1:65] = sk.sign(bytes(tx[msg_offset:]))[:64]
    sig = rpc("sendTransaction", [base64.b64encode(bytes(tx)).decode(), {"encoding": "base64", "maxRetries": 3}])
    return "confirmed" if wait_confirm(sig) else "FAILED (see link above)"

def get_token_bal(wallet, mint):
    res = rpc("getTokenAccountsByOwner", [wallet, {"mint": mint}, {"encoding": "jsonParsed"}]) or {}
    return sum(int(i["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]) for i in res.get("value", []))

def inspect_and_copy(sk, wallet, sig):
    tx = rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1}])
    if not tx or tx.get("meta", {}).get("err"):
        return
    pre = {b["mint"]: int(b["uiTokenAmount"]["amount"]) for b in tx["meta"].get("preTokenBalances", []) if b.get("owner") == TARGET_WALLET}
    post = {b["mint"]: int(b["uiTokenAmount"]["amount"]) for b in tx["meta"].get("postTokenBalances", []) if b.get("owner") == TARGET_WALLET}
    for mint in set(pre) | set(post):
        if mint in (SOL_MINT, USDC_MINT):
            continue
        diff = post.get(mint, 0) - pre.get(mint, 0)
        if diff > 0:
            print(f"[{time.strftime('%X')}] Target BOUGHT {mint} -> copying buy...")
            print("Buy Tx:", jup_swap(sk, wallet, SOL_MINT, mint, BUY_LAMPORTS))
        elif diff < 0:
            bal = get_token_bal(wallet, mint)
            if bal > 0:
                print(f"[{time.strftime('%X')}] Target SOLD {mint} -> selling {bal}...")
                print("Sell Tx:", jup_swap(sk, wallet, mint, SOL_MINT, bal))

if __name__ == "__main__":
    if not PRIV_KEY or not TARGET_WALLET:
        raise SystemExit("Set SOL_PRIVATE_KEY and TARGET_WALLET environment variables first.")
    raw = b58decode(PRIV_KEY.strip())
    sk = SigningKey(raw[:32])
    wallet = b58encode(raw[32:] or sk.get_verifying_key().to_bytes())
    print(f"Copy-trading {TARGET_WALLET} from {wallet} ({'PAPER - nothing is sent' if DRY_RUN else 'LIVE'}, poll {POLL_SEC}s)...")
    sigs = rpc("getSignaturesForAddress", [TARGET_WALLET, {"limit": 5}]) or []
    seen = {s["signature"] for s in sigs}
    while True:
        try:
            latest = rpc("getSignaturesForAddress", [TARGET_WALLET, {"limit": 5}]) or []
            for s in reversed(latest):
                sig = s["signature"]
                if sig not in seen:
                    seen.add(sig)
                    inspect_and_copy(sk, wallet, sig)
        except Exception as e:
            print(f"[{time.strftime('%X')}] Error: {e}")
        time.sleep(POLL_SEC)
