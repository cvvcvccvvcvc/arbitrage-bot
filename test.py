# requirements: pip install web3
from web3 import Web3
import json
import time
import requests
import os
from dotenv import load_dotenv

load_dotenv()

def get_nonce(address):
  return w3.eth.get_transaction_count(address)

def build_sign_send(func_tx, value=0):
  tx_dict = {
    "from": MY_ADDRESS,
    "nonce": get_nonce(MY_ADDRESS),
    "value": value,
    "chainId": CHAIN_ID,
    "gasPrice": w3.eth.generate_gas_price() or w3.eth.gas_price,
  }
  tx = func_tx.build_transaction(tx_dict)
  try:
    gas_est = w3.eth.estimate_gas(tx)
  except Exception as e:
    print("estimate_gas failed:", e)
    gas_est = 300_000
  tx["gas"] = int(gas_est * 1.2)
  signed = w3.eth.account.sign_transaction(tx, PRIVATE_KEY)
  tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
  print("tx sent:", tx_hash.hex())
  receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=600)
  print("receipt status:", receipt.status)
  return receipt

def deposit(deposit0_wei: int, deposit1_wei: int, to_address: str):
  func = vault.functions.deposit(deposit0_wei, deposit1_wei, Web3.to_checksum_address(to_address))
  return build_sign_send(func)

def withdraw(shares_wei: int, to_address: str):
  func = vault.functions.withdraw(shares_wei, Web3.to_checksum_address(to_address))
  return build_sign_send(func)
def fetch_output(receipt):
  global MY_ADDRESS
  transfer_topic = Web3.keccak(text="Transfer(address,address,uint256)").hex()
  result = {}
  print("Token transfers in this transaction:")
  for log in receipt.logs:
    if log.topics[0].hex() == transfer_topic:
      from_addr = "0x" + log.topics[1].hex()[-40:]
      to_addr = "0x" + log.topics[2].hex()[-40:]
      token_address = log.address
      value = int.from_bytes(log.data, byteorder='big')
      if to_addr.lower() == MY_ADDRESS.lower():
        if token_address not in result:
          result[token_address] = 0
        result[token_address] += value
        # print(f"From: {from_addr}, To: {to_addr}, Value (raw): {value}")

  return result

            
MY_ADDRESS = Web3.to_checksum_address(os.getenv("MY_ADDRESS"))
TO_ADDRESS = MY_ADDRESS
VAULT_ADDRESS = Web3.to_checksum_address("0x7FA4ee13f7dCB6BB0DEEa72f24Bb5598AC3f30C5")
BSC_RPC = 'https://go.getblock.asia/' + os.getenv("BSC_RPC")
PRIVATE_KEY = os.getenv("PRIVATE_KEY")
BSCSCAN_API_KEY = os.getenv("BSCSCAN_API_KEY")
CHAIN_ID = 56  
ABI_FOLDER = "abis" 
abi_file_path1 = os.path.join(ABI_FOLDER, f"{VAULT_ADDRESS}.json")
abi_file_path2 = os.path.join(ABI_FOLDER, f"0x55d398326f99059fF775485246999027B3197955.json")  # USDT

print("Connecting to BSC RPC...")
w3 = Web3(Web3.HTTPProvider(BSC_RPC))
assert w3.is_connected(), "Не удалось подключиться к BSC RPC"
print("Подключено к BSC")

print("Loading contract ABIs...")
with open(abi_file_path1, "r") as f:
  contract_abi = json.load(f)
vault = w3.eth.contract(address=VAULT_ADDRESS, abi=contract_abi)
with open(abi_file_path2, "r") as f:
  erc20_abi = json.load(f)
print("ABIs загружены")

if __name__ == "__main__":
  # print("Reading vault token0/token1...")
  # token0 = vault.functions.token0().call()
  # token1 = vault.functions.token1().call()
  # print("token0:", token0)
  # print("token1:", token1)
  # if token0 == '0x55d398326f99059fF775485246999027B3197955':  # USDT
  #     print("t0 is usd")
  # elif token1 == '0x55d398326f99059fF775485246999027B3197955':
  #     print("t1 is usd")

  # print("Approving vault to spend tokens...")
  # token0_contract = w3.eth.contract(address='0x55d398326f99059fF775485246999027B3197955', abi=erc20_abi)
  # amount_to_approve = 1000 * 10**18  # example
  # approve_tx = token0_contract.functions.approve(VAULT_ADDRESS, amount_to_approve)
  # build_sign_send(approve_tx)
  # print("Approved vault to spend tokens")

  dep_token_amnt = 2 * 10**18  # 0.1 USDT (6 decimals)
  print(f'deposit {dep_token_amnt} USDT to vault')
  receipt = deposit(dep_token_amnt, 0, MY_ADDRESS)
  # print("succesful. Deposit receipt:", receipt)

  lp_token_address = VAULT_ADDRESS  # если vault сам является ERC20 LP токеном
  lp_contract = w3.eth.contract(address=lp_token_address, abi=erc20_abi)
  lp_balance = lp_contract.functions.balanceOf(MY_ADDRESS).call()

  print(F'withdraw {lp_balance/10**18} LP from vault')
  receipt = withdraw(lp_balance, MY_ADDRESS)
  # print("Withdraw receipt:", receipt)

  output = fetch_output(receipt)

  print("Received token totals:")
  for token, total in output.items():
    print(f"Token contract: {token}, Total received (raw): {total}")
  sqrt_price = 157973952751533292472405213736 
  price = 1 / (sqrt_price/2**96)**2
  print((output['0xF4C8E32EaDEC4BFe97E0F595AdD0f4450a863a11']/10**18 * price + output['0x55d398326f99059fF775485246999027B3197955']/10**18) / (dep_token_amnt/10**18))