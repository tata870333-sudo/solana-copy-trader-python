# Pure-Python Solana Wallet Copy-Trader (Termux / No-Rust)

Lightweight Solana wallet copy-trading bot using Jupiter Swap API v1 and pure25519.

## Run

    pip install pure25519
    export SOL_PRIVATE_KEY="your_base58_key"
    export TARGET_WALLET="whale_wallet_address"
    export JUP_API_KEY="your_jup_key"
    python3 copy_trader.py
