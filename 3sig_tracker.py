from flask import Flask, render_template, request, jsonify
import json
import os
from datetime import datetime

app = Flask(__name__)

# Data storage file
DATA_FILE = '3sig_data.json'

class ThreeSigTracker:
    def __init__(self):
        self.quarters = []
        self.ignore_sell_signals = 0
        self.spy_high_2y = 0
        self.load_data()
    
    def load_data(self):
        """Load existing data from file"""
        if os.path.exists(DATA_FILE):
            try:
                with open(DATA_FILE, 'r') as f:
                    data = json.load(f)
                    self.quarters = data.get('quarters', [])
                    self.ignore_sell_signals = data.get('ignore_sell_signals', 0)
                    self.spy_high_2y = data.get('spy_high_2y', 0)
            except:
                self.quarters = []
    
    def save_data(self):
        """Save data to file"""
        data = {
            'quarters': self.quarters,
            'ignore_sell_signals': self.ignore_sell_signals,
            'spy_high_2y': self.spy_high_2y
        }
        with open(DATA_FILE, 'w') as f:
            json.dump(data, f, indent=2)
    
    def calculate_signal_line(self, previous_stock_balance, quarterly_contribution, growth_target):
        """Calculate signal line based on 3Sig rules"""
        growth_factor = 1 + (growth_target / 100)
        growth = previous_stock_balance * growth_factor
        half_contribution = quarterly_contribution / 2
        return growth + half_contribution
    
    def check_spy_drop(self, current_tqqq):
        """Check if TQQQ dropped more than 30% from 2-year high"""
        if self.spy_high_2y > 0:
            drop_percentage = (current_tqqq - self.spy_high_2y) / self.spy_high_2y
            return drop_percentage <= -0.30
        return False
    
    def update_spy_high(self, current_tqqq):
        """Update 2-year TQQQ high"""
        if current_tqqq > self.spy_high_2y:
            self.spy_high_2y = current_tqqq
    
    def determine_action(self, signal_line, current_stock_balance, stock_price, limit_price=None):
        """Determine buy/sell/hold action"""
        difference = current_stock_balance - signal_line  # Changed: current - signal line
        
        # Use limit price if provided, otherwise use current price
        action_price = limit_price if limit_price and limit_price > 0 else stock_price
        
        if abs(difference) < 50:  # Close to zero threshold
            return "HOLD", 0, action_price
        elif difference > 0:
            # Current balance is higher than signal line - SELL excess
            shares = difference / action_price
            return "SELL", shares, action_price
        else:
            # Current balance is lower than signal line - BUY to reach target
            shares = abs(difference) / action_price
            return "BUY", shares, action_price
    
    def calculate_max_affordable_shares(self, quarter):
        """Calculate maximum shares we can buy without going negative on bonds"""
        current_bond_balance = quarter['bond_balance_before']
        bond_price = quarter['bond_price']
        tqqq_price = quarter['tqqq_price']
        
        # Maximum bond shares we can sell
        max_bond_shares_to_sell = quarter['bond_shares_before']
        
        # Maximum cash we can get from bonds
        max_cash_from_bonds = max_bond_shares_to_sell * bond_price
        
        # Maximum shares we can buy with available bond cash
        max_affordable_shares = max_cash_from_bonds / tqqq_price
        
        return round(max_affordable_shares)

    def add_quarter_with_limit(self, quarter_data, max_shares):
        """Add quarter with a maximum share limit to prevent negative bond balance"""
        quarter = quarter_data.copy()
        
        # Calculate signal line (accounting for contribution already added to stocks)
        if len(self.quarters) > 0:
            last_quarter = self.quarters[-1]
            previous_stock_balance = last_quarter['ending_stock_balance']
            # Add the stock portion of this quarter's contribution to previous balance
            stock_contribution_this_quarter = quarter['quarterly_contribution'] * 0.5
            adjusted_previous_balance = previous_stock_balance + stock_contribution_this_quarter
            signal_line = self.calculate_signal_line(
                adjusted_previous_balance, 
                0,  # No additional contribution since it's already added
                quarter['growth_target']
            )
        else:
            # First quarter - signal line is based on starting balance plus stock contribution
            stock_contribution_this_quarter = quarter['quarterly_contribution'] * 0.5
            adjusted_starting_balance = quarter['stock_balance_before'] + stock_contribution_this_quarter
            signal_line = adjusted_starting_balance * (1 + quarter['growth_target'] / 100)
        
        # Calculate current balance (end of quarter before action)
        current_stock_balance = quarter['stock_shares_before'] * quarter['tqqq_price']
        
        # Determine action using current balance (end of quarter)
        action, shares, action_price = self.determine_action(
            signal_line, 
            current_stock_balance, 
            quarter['tqqq_price'], 
            quarter['limit_price']
        )
        
        # Round shares to nearest whole number
        shares = round(shares)
        
        # Limit shares to maximum affordable amount
        if action == "BUY" and shares > max_shares:
            shares = max_shares
            portfolio_note = f"Limited buy to {shares} shares (bond constraint)"
        
        # Apply 60/40 portfolio rule for SELL actions
        portfolio_note = ""
        if action == "SELL" and shares > 0:
            # Calculate what the portfolio would look like after selling
            potential_stock_shares = quarter['stock_shares_before'] - shares
            potential_stock_balance = potential_stock_shares * quarter['tqqq_price']
            potential_bond_balance = quarter['bond_balance_before'] + (shares * action_price)
            potential_total_balance = potential_stock_balance + potential_bond_balance
            
            # Check if this would put stocks below 60%
            if potential_total_balance > 0:
                potential_stock_percentage = (potential_stock_balance / potential_total_balance) * 100
                if potential_stock_percentage < 60:
                    # Calculate maximum shares we can sell while maintaining 60% stocks
                    target_stock_percentage = 60
                    target_bond_percentage = 40
                    
                    # Calculate the maximum stock balance we can have (60% of total)
                    max_stock_balance = potential_total_balance * (target_stock_percentage / 100)
                    max_stock_shares = max_stock_balance / quarter['tqqq_price']
                    
                    # Calculate how many shares we can actually sell
                    max_shares_to_sell = quarter['stock_shares_before'] - max_stock_shares
                    max_shares_to_sell = max(0, round(max_shares_to_sell))
                    
                    if max_shares_to_sell < shares:
                        shares = max_shares_to_sell
                        portfolio_note = f"Limited sell to {shares} shares (60% rule)"
                        
                        # If we can't sell any shares, change to HOLD
                        if shares == 0:
                            action = "HOLD"
                            portfolio_note = "HOLD - Would violate 60% rule"
        
        print(f"DEBUG - Action: {action}, Shares: {shares}")
        if portfolio_note:
            print(f"DEBUG - Portfolio Note: {portfolio_note}")
        
        # Calculate ending balances and shares
        if action == "BUY":
            # Buy shares: sell bonds to pay for stocks
            bond_shares_to_sell = (shares * action_price) / quarter['bond_price']
            ending_stock_shares = quarter['stock_shares_before'] + shares
            ending_bond_shares = quarter['bond_shares_before'] - bond_shares_to_sell
            # Round all share counts
            ending_stock_shares = round(ending_stock_shares)
            ending_bond_shares = round(ending_bond_shares)
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
        elif action == "SELL":
            # Sell shares: move proceeds to bonds
            bond_shares_to_buy = (shares * action_price) / quarter['bond_price']
            ending_stock_shares = quarter['stock_shares_before'] - shares
            ending_bond_shares = quarter['bond_shares_before'] + bond_shares_to_buy
            # Round all share counts
            ending_stock_shares = round(ending_stock_shares)
            ending_bond_shares = round(ending_bond_shares)
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
        else:  # HOLD
            ending_stock_shares = quarter['stock_shares_before']
            ending_bond_shares = quarter['bond_shares_before']
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
        
        # Add quarterly contribution split between stocks and bonds
        if quarter['quarterly_contribution'] > 0:
            # Split contribution: 50% to stocks, 50% to bonds
            stock_contribution = quarter['quarterly_contribution'] * 0.5
            bond_contribution = quarter['quarterly_contribution'] * 0.5
            
            # Add stock shares from contribution
            stock_shares_from_contribution = stock_contribution / quarter['tqqq_price']
            ending_stock_shares += stock_shares_from_contribution
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            
            # Add bond shares from contribution
            bond_shares_from_contribution = bond_contribution / quarter['bond_price']
            ending_bond_shares += bond_shares_from_contribution
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
            
            if portfolio_note:
                portfolio_note += f" | Added ${quarter['quarterly_contribution']:.2f} contribution (50% stocks, 50% bonds)"
            else:
                portfolio_note = f"Added ${quarter['quarterly_contribution']:.2f} contribution (50% stocks, 50% bonds)"
        
        total_balance = ending_stock_balance + ending_bond_balance
        bond_percentage = (ending_bond_balance / total_balance * 100) if total_balance > 0 else 0
        
        # Check for TQQQ drop trigger
        tqqq_drop_triggered = self.check_spy_drop(quarter['tqqq_price'])
        if tqqq_drop_triggered:
            self.ignore_sell_signals = 2  # Changed from 4 to 2 for 9Sig
            self.spy_high_2y = quarter['tqqq_price']
        
        # Update ignore sell signals count BEFORE calculating ending balances
        if action == "SELL" and self.ignore_sell_signals > 0:
            self.ignore_sell_signals -= 1
            action = "HOLD"
            shares = 0
            order_adjust = f"Ignored (TQQQ Drop)"
        else:
            order_adjust = ""
        
        # Update SPY high if needed
        self.update_spy_high(quarter['tqqq_price'])
        
        # Recalculate ending balances if action was changed to HOLD
        if action == "HOLD":
            ending_stock_shares = quarter['stock_shares_before']
            ending_bond_shares = quarter['bond_shares_before']
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
            total_balance = ending_stock_balance + ending_bond_balance
            bond_percentage = (ending_bond_balance / total_balance * 100) if total_balance > 0 else 0
        
        # Add cash addition note if applicable
        if 'cash_added' in quarter:
            print(f"DEBUG - Cash added: ${quarter['cash_added']:.2f}")
            if portfolio_note:
                portfolio_note += f" | Added ${quarter['cash_added']:.2f} cash"
            else:
                portfolio_note = f"Added ${quarter['cash_added']:.2f} cash"
            print(f"DEBUG - Final portfolio note: {portfolio_note}")
        
        # Store quarter data with all calculated values
        quarter_data = {
            'quarter': quarter['quarter'],
            'tqqq_price': quarter['tqqq_price'],
            'bond_price': quarter['bond_price'],
            'quarterly_contribution': quarter['quarterly_contribution'],
            'extra_cash': quarter.get('cash_added', 0),
            'stock_shares_before': round(quarter['stock_shares_before']),
            'bond_shares_before': round(quarter['bond_shares_before']),
            'stock_balance_before': quarter['stock_balance_before'],
            'bond_balance_before': quarter['bond_balance_before'],
            'signal_line': round(signal_line, 2),
            'action': action,
            'shares': shares,
            'ending_stock_shares': ending_stock_shares,
            'ending_bond_shares': ending_bond_shares,
            'ending_stock_balance': round(ending_stock_balance, 2),
            'ending_bond_balance': round(ending_bond_balance, 2),
            'total_balance': round(total_balance, 2),
            'bond_percentage': round(bond_percentage, 1),
            'tqqq_drop': "Yes" if tqqq_drop_triggered else "No",
            'order_adjust': order_adjust,
            'portfolio_note': portfolio_note
        }
        
        self.quarters.append(quarter_data)
        self.save_data()
        
        return {
            'success': True,
            'quarter': quarter_data,
            'all_quarters': self.quarters
        }

    def add_quarter(self, quarter_data):
        """Add a new quarter to the tracker"""
        quarter = {
            'quarter': quarter_data['quarter'],
            'tqqq_price': float(quarter_data['tqqq_price']),
            'bond_price': float(quarter_data['bond_price']),
            'quarterly_contribution': float(quarter_data['quarterly_contribution']),
            'growth_target': float(quarter_data['growth_target']),
            'stock_shares_before': float(quarter_data['stock_shares_before']),
            'bond_shares_before': float(quarter_data['bond_shares_before']),
            'stock_balance_before': float(quarter_data['stock_balance_before']),
            'bond_balance_before': float(quarter_data['bond_balance_before']),
            'limit_price': float(quarter_data['limit_price']) if quarter_data['limit_price'] else None,
            'reset_allocation': quarter_data['reset_allocation'],
            'order_filled': quarter_data['order_filled']
        }
        
        # Add cash_added field if present
        if 'cash_added' in quarter_data:
            quarter['cash_added'] = float(quarter_data['cash_added'])
        
        # Update TQQQ high
        self.update_spy_high(quarter['tqqq_price'])
        
        # Calculate signal line (accounting for contribution already added to stocks)
        if len(self.quarters) > 0:
            last_quarter = self.quarters[-1]
            previous_stock_balance = last_quarter['ending_stock_balance']
            # Add the stock portion of this quarter's contribution to previous balance
            stock_contribution_this_quarter = quarter['quarterly_contribution'] * 0.5
            adjusted_previous_balance = previous_stock_balance + stock_contribution_this_quarter
            signal_line = self.calculate_signal_line(
                adjusted_previous_balance, 
                0,  # No additional contribution since it's already added
                quarter['growth_target']
            )
        else:
            # First quarter - signal line is based on starting balance plus stock contribution
            stock_contribution_this_quarter = quarter['quarterly_contribution'] * 0.5
            adjusted_starting_balance = quarter['stock_balance_before'] + stock_contribution_this_quarter
            signal_line = adjusted_starting_balance * (1 + quarter['growth_target'] / 100)
        
        # Calculate current balance (end of quarter before action)
        current_stock_balance = quarter['stock_shares_before'] * quarter['tqqq_price']
        
        # Debug output
        print(f"DEBUG - Quarter: {quarter['quarter']}")
        print(f"DEBUG - Starting Balance: {quarter['stock_balance_before']}")
        print(f"DEBUG - Current Balance (shares × price): {current_stock_balance}")
        print(f"DEBUG - Signal Line: {signal_line}")
        print(f"DEBUG - Difference: {current_stock_balance - signal_line}")
        
        # Determine action using current balance (end of quarter)
        action, shares, action_price = self.determine_action(
            signal_line, 
            current_stock_balance, 
            quarter['tqqq_price'], 
            quarter['limit_price']
        )
        
        # Round shares to nearest whole number
        shares = round(shares)
        
        # Apply 60/40 portfolio rule for SELL actions
        portfolio_note = ""
        if action == "SELL" and shares > 0:
            # Calculate what the portfolio would look like after selling
            potential_stock_shares = quarter['stock_shares_before'] - shares
            potential_stock_balance = potential_stock_shares * quarter['tqqq_price']
            potential_bond_balance = quarter['bond_balance_before'] + (shares * action_price)
            potential_total_balance = potential_stock_balance + potential_bond_balance
            
            # Check if this would put stocks below 60%
            if potential_total_balance > 0:
                potential_stock_percentage = (potential_stock_balance / potential_total_balance) * 100
                if potential_stock_percentage < 60:
                    # Calculate maximum shares we can sell while maintaining 60% stocks
                    target_stock_percentage = 60
                    target_bond_percentage = 40
                    
                    # Calculate the maximum stock balance we can have (60% of total)
                    max_stock_balance = potential_total_balance * (target_stock_percentage / 100)
                    max_stock_shares = max_stock_balance / quarter['tqqq_price']
                    
                    # Calculate how many shares we can actually sell
                    max_shares_to_sell = quarter['stock_shares_before'] - max_stock_shares
                    max_shares_to_sell = max(0, round(max_shares_to_sell))
                    
                    if max_shares_to_sell < shares:
                        shares = max_shares_to_sell
                        portfolio_note = f"Limited sell to {shares} shares (60% rule)"
                        
                        # If we can't sell any shares, change to HOLD
                        if shares == 0:
                            action = "HOLD"
                            portfolio_note = "HOLD - Would violate 60% rule"
        
        print(f"DEBUG - Action: {action}, Shares: {shares}")
        if portfolio_note:
            print(f"DEBUG - Portfolio Note: {portfolio_note}")
        
        # Calculate ending balances and shares
        if action == "BUY":
            # Buy shares: sell bonds to pay for stocks
            bond_shares_to_sell = (shares * action_price) / quarter['bond_price']
            ending_stock_shares = quarter['stock_shares_before'] + shares
            ending_bond_shares = quarter['bond_shares_before'] - bond_shares_to_sell
            # Round all share counts
            ending_stock_shares = round(ending_stock_shares)
            ending_bond_shares = round(ending_bond_shares)
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
        elif action == "SELL":
            # Sell shares: move proceeds to bonds
            bond_shares_to_buy = (shares * action_price) / quarter['bond_price']
            ending_stock_shares = quarter['stock_shares_before'] - shares
            ending_bond_shares = quarter['bond_shares_before'] + bond_shares_to_buy
            # Round all share counts
            ending_stock_shares = round(ending_stock_shares)
            ending_bond_shares = round(ending_bond_shares)
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
        else:  # HOLD
            ending_stock_shares = quarter['stock_shares_before']
            ending_bond_shares = quarter['bond_shares_before']
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
        
        # Add quarterly contribution split between stocks and bonds
        if quarter['quarterly_contribution'] > 0:
            # Split contribution: 50% to stocks, 50% to bonds
            stock_contribution = quarter['quarterly_contribution'] * 0.5
            bond_contribution = quarter['quarterly_contribution'] * 0.5
            
            # Add stock shares from contribution
            stock_shares_from_contribution = stock_contribution / quarter['tqqq_price']
            ending_stock_shares += stock_shares_from_contribution
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            
            # Add bond shares from contribution
            bond_shares_from_contribution = bond_contribution / quarter['bond_price']
            ending_bond_shares += bond_shares_from_contribution
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
            
            if portfolio_note:
                portfolio_note += f" | Added ${quarter['quarterly_contribution']:.2f} contribution (50% stocks, 50% bonds)"
            else:
                portfolio_note = f"Added ${quarter['quarterly_contribution']:.2f} contribution (50% stocks, 50% bonds)"
        
        # Check for negative bond balance (skip for first quarter)
        if ending_bond_balance < 0 and len(self.quarters) > 0:
            return {
                'success': False,
                'error': 'negative_bond_balance',
                'message': f'This action would result in a negative bond balance of ${abs(ending_bond_balance):.2f}. Please add cash or reduce the buy amount.',
                'negative_amount': abs(ending_bond_balance),
                'current_action': action,
                'current_shares': shares,
                'max_affordable_shares': self.calculate_max_affordable_shares(quarter)
            }
        
        total_balance = ending_stock_balance + ending_bond_balance
        bond_percentage = (ending_bond_balance / total_balance * 100) if total_balance > 0 else 0
        
        # Check for TQQQ drop trigger
        tqqq_drop_triggered = self.check_spy_drop(quarter['tqqq_price'])
        if tqqq_drop_triggered:
            self.ignore_sell_signals = 2
            self.spy_high_2y = quarter['tqqq_price']
        
        # Update ignore sell signals count BEFORE calculating ending balances
        if action == "SELL" and self.ignore_sell_signals > 0:
            self.ignore_sell_signals -= 1
            action = "HOLD"
            shares = 0
            order_adjust = f"Ignored (TQQQ Drop)"
        else:
            order_adjust = ""
        
        # Update SPY high if needed
        self.update_spy_high(quarter['tqqq_price'])
        
        # Recalculate ending balances if action was changed to HOLD
        if action == "HOLD":
            ending_stock_shares = quarter['stock_shares_before']
            ending_bond_shares = quarter['bond_shares_before']
            ending_stock_balance = ending_stock_shares * quarter['tqqq_price']
            ending_bond_balance = ending_bond_shares * quarter['bond_price']
            total_balance = ending_stock_balance + ending_bond_balance
            bond_percentage = (ending_bond_balance / total_balance * 100) if total_balance > 0 else 0
        
        # Add cash addition note if applicable
        if 'cash_added' in quarter:
            print(f"DEBUG - Cash added: ${quarter['cash_added']:.2f}")
            if portfolio_note:
                portfolio_note += f" | Added ${quarter['cash_added']:.2f} cash"
            else:
                portfolio_note = f"Added ${quarter['cash_added']:.2f} cash"
            print(f"DEBUG - Final portfolio note: {portfolio_note}")
        
        # Store quarter data with all calculated values
        quarter_data = {
            'quarter': quarter['quarter'],
            'tqqq_price': quarter['tqqq_price'],
            'bond_price': quarter['bond_price'],
            'quarterly_contribution': quarter['quarterly_contribution'],
            'extra_cash': quarter.get('cash_added', 0),
            'stock_shares_before': round(quarter['stock_shares_before']),
            'bond_shares_before': round(quarter['bond_shares_before']),
            'stock_balance_before': quarter['stock_balance_before'],
            'bond_balance_before': quarter['bond_balance_before'],
            'signal_line': round(signal_line, 2),
            'action': action,
            'shares': shares,
            'ending_stock_shares': ending_stock_shares,
            'ending_bond_shares': ending_bond_shares,
            'ending_stock_balance': round(ending_stock_balance, 2),
            'ending_bond_balance': round(ending_bond_balance, 2),
            'total_balance': round(total_balance, 2),
            'bond_percentage': round(bond_percentage, 1),
            'tqqq_drop': "Yes" if tqqq_drop_triggered else "No",
            'order_adjust': order_adjust,
            'portfolio_note': portfolio_note
        }
        
        self.quarters.append(quarter_data)
        self.save_data()
        
        return quarter_data

# Initialize tracker
tracker = ThreeSigTracker()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/handle_negative_bond', methods=['POST'])
def handle_negative_bond():
    """Handle negative bond balance scenario"""
    try:
        data = request.get_json()
        quarter_data = data.get('quarter_data')
        user_choice = data.get('choice')  # 'add_cash' or 'reduce_buy'
        additional_cash = data.get('additional_cash', 0)
        
        if user_choice == 'add_cash':
            # Add cash to bond balance
            quarter_data['bond_balance_before'] += additional_cash
            quarter_data['bond_shares_before'] += additional_cash / quarter_data['bond_price']
            
            # Add note about cash addition
            quarter_data['cash_added'] = additional_cash
            
            # Recalculate the quarter with additional cash
            result = tracker.add_quarter(quarter_data)
            return jsonify({
                'success': True,
                'quarter': result,
                'all_quarters': tracker.quarters
            })
            
        elif user_choice == 'reduce_buy':
            # Reduce buy amount to what we can afford
            max_shares = tracker.calculate_max_affordable_shares(quarter_data)
            quarter_data['max_affordable_shares'] = max_shares
            
            # Recalculate signal line based on what we can afford
            if len(tracker.quarters) > 0:
                last_quarter = tracker.quarters[-1]
                previous_stock_balance = last_quarter['ending_stock_balance']
                signal_line = tracker.calculate_signal_line(
                    previous_stock_balance, 
                    quarter_data['quarterly_contribution'], 
                    quarter_data['growth_target']
                )
            else:
                signal_line = quarter_data['stock_balance_before'] * (1 + quarter_data['growth_target'] / 100) + quarter_data['quarterly_contribution'] / 2
            
            # Calculate what stock balance we can achieve with max shares
            affordable_stock_balance = quarter_data['stock_shares_before'] * quarter_data['tqqq_price'] + (max_shares * quarter_data['tqqq_price'])
            
            # Update signal line to what we can actually afford
            quarter_data['adjusted_signal_line'] = affordable_stock_balance
            
            # Recalculate the quarter with reduced buy amount
            result = tracker.add_quarter_with_limit(quarter_data, max_shares)
            return jsonify(result)
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

@app.route('/add_quarter', methods=['POST'])
def add_quarter():
    data = request.get_json()
    
    try:
        quarter_result = tracker.add_quarter(data)
        
        # Check if result indicates negative bond balance
        if not quarter_result.get('success') and quarter_result.get('error') == 'negative_bond_balance':
            return jsonify(quarter_result)
        
        return jsonify({
            'success': True,
            'quarter': quarter_result,
            'all_quarters': tracker.quarters
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

@app.route('/get_quarters')
def get_quarters():
    return jsonify(tracker.quarters)

@app.route('/get_last_quarter', methods=['GET'])
def get_last_quarter():
    """Get the last quarter's data for auto-filling"""
    if len(tracker.quarters) > 0:
        last_quarter = tracker.quarters[-1]
        return jsonify({
            'success': True,
            'data': {
                'stock_shares_before': last_quarter['ending_stock_shares'],
                'bond_shares_before': last_quarter['ending_bond_shares'],
                'stock_balance_before': last_quarter['ending_stock_balance'],
                'bond_balance_before': last_quarter['ending_bond_balance']
            }
        })
    else:
        return jsonify({
            'success': True,
            'data': {
                'stock_shares_before': 0,
                'bond_shares_before': 0,
                'stock_balance_before': 0,
                'bond_balance_before': 0
            }
        })

@app.route('/delete_quarter', methods=['POST'])
def delete_quarter():
    """Delete a specific quarter"""
    try:
        data = request.get_json()
        quarter_to_delete = data.get('quarter')
        
        # Find and remove the quarter
        original_length = len(tracker.quarters)
        tracker.quarters = [q for q in tracker.quarters if q['quarter'] != quarter_to_delete]
        
        if len(tracker.quarters) < original_length:
            tracker.save_data()
            return jsonify({
                'success': True,
                'message': f'Quarter {quarter_to_delete} deleted successfully',
                'all_quarters': tracker.quarters
            })
        else:
            return jsonify({
                'success': False,
                'error': f'Quarter {quarter_to_delete} not found'
            })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

@app.route('/reset_data', methods=['POST'])
def reset_data():
    tracker.quarters = []
    tracker.ignore_sell_signals = 0
    tracker.spy_high_2y = 0
    tracker.save_data()
    return jsonify({'success': True})

@app.route('/projection')
def projection():
    """Projection graph page"""
    return render_template('projection.html')

@app.route('/export_data', methods=['GET'])
def export_data():
    """Export all data as JSON file"""
    try:
        data = {
            'quarters': tracker.quarters,
            'ignore_sell_signals': tracker.ignore_sell_signals,
            'spy_high_2y': tracker.spy_high_2y
        }
        
        from flask import send_file
        import tempfile
        import os
        
        # Create temporary file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            import json
            json.dump(data, f, indent=2)
            temp_path = f.name
        
        return send_file(temp_path, as_attachment=True, download_name='9sig_portfolio_data.json')
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

@app.route('/import_data', methods=['POST'])
def import_data():
    """Import data from JSON file"""
    try:
        if 'file' not in request.files:
            return jsonify({
                'success': False,
                'error': 'No file uploaded'
            })
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({
                'success': False,
                'error': 'No file selected'
            })
        
        import json
        file_content = file.read().decode('utf-8')
        print(f"DEBUG - Importing file content: {file_content[:500]}...")  # Debug output
        
        data = json.loads(file_content)
        print(f"DEBUG - Parsed data keys: {list(data.keys())}")  # Debug output
        
        # Validate data structure
        if 'quarters' not in data:
            return jsonify({
                'success': False,
                'error': f'Invalid file format. Expected "quarters" key, found: {list(data.keys())}'
            })
        
        # Update tracker with imported data
        tracker.quarters = data.get('quarters', [])
        tracker.ignore_sell_signals = data.get('ignore_sell_signals', 0)
        tracker.spy_high_2y = data.get('spy_high_2y', 0)
        
        print(f"DEBUG - Imported {len(tracker.quarters)} quarters")  # Debug output
        
        # Save to local storage
        tracker.save_data()
        
        return jsonify({
            'success': True,
            'message': f'Successfully imported {len(tracker.quarters)} quarters',
            'all_quarters': tracker.quarters
        })
    except json.JSONDecodeError as e:
        return jsonify({
            'success': False,
            'error': f'Invalid JSON file: {str(e)}'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Import error: {str(e)}'
        })

@app.route('/debug_file', methods=['POST'])
def debug_file():
    """Debug route to check file structure"""
    try:
        if 'file' not in request.files:
            return jsonify({
                'success': False,
                'error': 'No file uploaded'
            })
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({
                'success': False,
                'error': 'No file selected'
            })
        
        import json
        file_content = file.read().decode('utf-8')
        
        try:
            data = json.loads(file_content)
            return jsonify({
                'success': True,
                'file_size': len(file_content),
                'data_keys': list(data.keys()),
                'quarters_count': len(data.get('quarters', [])),
                'sample_quarter': data.get('quarters', [])[0] if data.get('quarters') else None,
                'file_preview': file_content[:1000]
            })
        except json.JSONDecodeError as e:
            return jsonify({
                'success': False,
                'error': f'JSON decode error: {str(e)}',
                'file_preview': file_content[:500]
            })
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Debug error: {str(e)}'
        })

@app.route('/get_projection_data', methods=['GET'])
def get_projection_data():
    """Get data for projection graph"""
    try:
        # Get current portfolio value from last quarter
        current_value = 0
        if len(tracker.quarters) > 0:
            current_value = tracker.quarters[-1]['total_balance']
        
        # Calculate projection for next 20 years (80 quarters)
        projection_data = []
        growth_rate = 0.09  # 9% annual growth (stock portion only)
        
        # Get current stock value from last quarter
        current_stock_value = 0
        if len(tracker.quarters) > 0:
            current_stock_value = tracker.quarters[-1]['ending_stock_balance']
        
        # Get current year from last quarter or use 2024 as default
        current_year = 2024
        if len(tracker.quarters) > 0:
            last_quarter = tracker.quarters[-1]['quarter']
            # Extract year from quarter string (e.g., "Q4 2018" -> 2018)
            try:
                current_year = int(last_quarter.split()[-1])
            except:
                current_year = 2024
        
        for year in range(20):
            for quarter in range(4):
                quarter_num = quarter + 1
                year_num = current_year + year
                quarter_name = f"Q{quarter_num} {year_num}"
                
                # Calculate projected stock value (9% growth on stock portion only)
                quarters_from_now = year * 4 + quarter
                projected_stock_value = current_stock_value * (1 + growth_rate/4) ** quarters_from_now
                
                # Add bond portion (assume it stays constant)
                bond_value = current_value - current_stock_value
                projected_value = projected_stock_value + bond_value
                
                projection_data.append({
                    'quarter': quarter_name,
                    'projected_value': round(projected_value, 2)
                })
        
        return jsonify({
            'success': True,
            'current_value': current_value,
            'projection_data': projection_data
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

if __name__ == '__main__':
    app.run(debug=True) 