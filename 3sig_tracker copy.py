from flask import Flask, render_template, request, jsonify
import math

app = Flask(__name__)

class ThreeSigCalculator:
    def __init__(self):
        self.last_stock_balance = 0
        self.last_bond_balance = 0
        
    def calculate_signal_line(self, previous_stock_balance, quarterly_contribution, growth_target):
        """Calculate the signal line based on 3Sig rules using previous quarter's ending balance"""
        growth_factor = 1 + (growth_target / 100)
        growth = previous_stock_balance * growth_factor
        half_contribution = quarterly_contribution / 2
        return growth + half_contribution
    
    def determine_action(self, signal_line, current_stock_balance, stock_price, limit_price=None):
        """Determine buy/sell/hold action"""
        difference = signal_line - current_stock_balance
        
        # Use limit price if provided, otherwise use current price
        action_price = limit_price if limit_price and limit_price > 0 else stock_price
        
        if abs(difference) < 50:  # Close to zero threshold
            return "HOLD", 0, action_price
        elif difference > 0:
            shares = difference / action_price
            return "BUY", shares, action_price
        else:
            shares = difference / action_price
            return "SELL", shares, action_price
    
    def calculate_ending_balances(self, action, shares, action_price, stock_shares, bond_shares, 
                                stock_price, bond_price, new_cash, reset_allocation):
        """Calculate ending balances after action"""
        
        if action == "BUY":
            # Buy stock shares
            stock_shares_bought = abs(shares)
            bond_shares_sold = (stock_shares_bought * action_price) / bond_price
            
            ending_stock_shares = stock_shares + stock_shares_bought
            ending_bond_shares = bond_shares - bond_shares_sold
            
        elif action == "SELL":
            # Sell stock shares
            stock_shares_sold = abs(shares)
            bond_shares_bought = (stock_shares_sold * action_price) / bond_price
            
            ending_stock_shares = stock_shares - stock_shares_sold
            ending_bond_shares = bond_shares + bond_shares_bought
            
        else:  # HOLD
            ending_stock_shares = stock_shares
            ending_bond_shares = bond_shares
        
        # Add new cash to bond fund
        if new_cash > 0:
            bond_shares_from_cash = new_cash / bond_price
            ending_bond_shares += bond_shares_from_cash
        
        # Calculate ending balances
        ending_stock_balance = ending_stock_shares * stock_price
        ending_bond_balance = ending_bond_shares * bond_price
        total_balance = ending_stock_balance + ending_bond_balance
        
        # Handle rebalancing if needed
        if reset_allocation == "yes":
            target_stock_allocation = 0.80  # 80% stock allocation
            target_stock_balance = total_balance * target_stock_allocation
            target_bond_balance = total_balance * (1 - target_stock_allocation)
            
            # Rebalance to target allocation
            ending_stock_balance = target_stock_balance
            ending_bond_balance = target_bond_balance
            
            ending_stock_shares = ending_stock_balance / stock_price
            ending_bond_shares = ending_bond_balance / bond_price
        
        return {
            'ending_stock_shares': ending_stock_shares,
            'ending_bond_shares': ending_bond_shares,
            'ending_stock_balance': ending_stock_balance,
            'ending_bond_balance': ending_bond_balance,
            'total_balance': total_balance,
            'bond_allocation': (ending_bond_balance / total_balance) * 100 if total_balance > 0 else 0
        }

# Initialize calculator
calculator = ThreeSigCalculator()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/calculate_3sig', methods=['POST'])
def calculate_3sig():
    data = request.get_json()
    
    # Extract form data
    round_shares = data.get('roundShares', 'yes')
    growth_target = data.get('growthTarget', 3)
    previous_stock_balance = data.get('previousStockBalance', 0)
    current_stock_balance = data.get('currentStockBalance', 0)
    bond_balance = data.get('bondBalance', 0)
    stock_allocation = data.get('stockAllocation', 80)
    new_cash = data.get('newCash', 0)
    stock_shares = data.get('stockShares', 0)
    stock_price = data.get('stockPrice', 0)
    bond_shares = data.get('bondShares', 0)
    bond_price = data.get('bondPrice', 0)
    limit_price = data.get('limitPrice', 0)
    reset_allocation = data.get('resetAllocation', 'no')
    order_filled = data.get('orderFilled', 'yes')
    
    # Debug: Print the values being used
    print(f"Debug - Previous Stock Balance: {previous_stock_balance}")
    print(f"Debug - Growth Target: {growth_target}")
    print(f"Debug - New Cash: {new_cash}")
    
    # Calculate signal line using previous quarter's ending balance
    signal_line = calculator.calculate_signal_line(previous_stock_balance, new_cash, growth_target)
    
    print(f"Debug - Signal Line: {signal_line}")
    
    # Determine action using current stock balance
    action, shares, action_price = calculator.determine_action(signal_line, current_stock_balance, stock_price, limit_price)
    
    # Round shares if requested
    if round_shares == 'yes':
        shares = round(shares)
    
    # Calculate ending balances
    ending_data = calculator.calculate_ending_balances(
        action, shares, action_price, stock_shares, bond_shares,
        stock_price, bond_price, new_cash, reset_allocation
    )
    
    # Prepare results
    calculation = {
        'signalLine': round(signal_line, 2),
        'action': action,
        'sharesToBuy': round(shares, 2) if action == "BUY" else 0,
        'sharesToSell': round(abs(shares), 2) if action == "SELL" else 0,
        'stockPrice': action_price,
        'endingStockBalance': round(ending_data['ending_stock_balance'], 2),
        'endingBondBalance': round(ending_data['ending_bond_balance'], 2),
        'totalValue': round(ending_data['total_balance'], 2),
        'bondAllocation': round(ending_data['bond_allocation'], 1),
        'endingStockShares': round(ending_data['ending_stock_shares'], 2),
        'endingBondShares': round(ending_data['ending_bond_shares'], 2)
    }
    
    return jsonify({
        'success': True,
        'calculation': calculation
    })

if __name__ == '__main__':
    app.run(debug=True) 