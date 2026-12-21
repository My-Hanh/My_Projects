# -*- coding: utf-8 -*-
"""
Tic-Tac-Toe controller TEMPLATE

Autor: stdm
Creation: Feb 14, 2018

"""

import random
import t3_agent as agent # <- implement and include your own learning agent
import t3_engine as engine
import pickle


#Some definitions to configure the behaviour of this controller
training_mode = False

# Name der Datei, in der das trainierte Modell gespeichert wird / geladen wird
model_file_name = "tictactoe_td.pkl"

def get_legal_moves(board):
    """
    Liefert eine Liste gültiger Züge für das gegebene Brett.
    Versucht zuerst, eine engine-Funktion zu verwenden, sonst Fallback.
    Rückgabe: Liste von 1-basierten Feldnummern (1..9).
    """
    if hasattr(engine, 'get_legal_moves'):
        return engine.get_legal_moves(board)

    moves = []
    try:
        for i, cell in enumerate(board):
            if cell in (None, '', ' '):
                moves.append(i + 1)
        return moves
    except Exception:
        return [i + 1 for i in range(9)]

def is_terminal(board):
    """
    Prüft, ob das Spiel beendet ist.
    Nutzt engine.is_terminal falls vorhanden, sonst engine.evaluate.
    """
    if hasattr(engine, 'is_terminal'):
        return engine.is_terminal(board)
    game_over, _, _ = engine.evaluate(board)
    return bool(game_over)

def get_winner(board):
    """
    Liefert 'X' oder 'O' wenn ein Gewinner existiert, sonst None (bei Unentschieden).
    Versucht engine.get_winner, sonst engine.evaluate.
    """
    if hasattr(engine, 'get_winner'):
        return engine.get_winner(board)
    _, who_won, _ = engine.evaluate(board)
    if who_won in ('X', 'O'):
        return who_won
    return None

#control both training and playing
def main():
    random.seed()
    
    print('Welcome to the Tic-Tac-Toe self-play RL agent environment.')
    engine.print_help()

    #train a RL agent by self-play
    if training_mode:
        V = {}
        exploration_rate = 0.1
        step_size = 0.1
        N_GAMES = 100_000

        for episode in range(N_GAMES):
            board = engine.get_initial_board()

            # play one full self-play game
            while not is_terminal(board):
                current_player = engine.whos_turn(board) if hasattr(engine, 'whos_turn') else 'X'
                s = agent.encode_state(board)
                V.setdefault(s, 0.5)

                legal_moves = get_legal_moves(board)

                # ε-greedy: X maximizes, O minimizes (since V is prob X wins)
                if random.random() < exploration_rate:
                    action = random.choice(legal_moves)
                else:
                    best_value = None
                    best_moves = []
                    for move in legal_moves:
                        next_board = engine.make_move(board, move, current_player)
                        s_prime = agent.encode_state(next_board)
                        v_sp = V.get(s_prime, 0.5)

                        if best_value is None:
                            best_value = v_sp
                            best_moves = [move]
                        else:
                            better = (v_sp > best_value) if current_player == 'X' else (v_sp < best_value)
                            if better:
                                best_value = v_sp
                                best_moves = [move]
                            elif v_sp == best_value:
                                best_moves.append(move)

                    action = random.choice(best_moves)

                # apply move
                new_board = engine.make_move(board, action, current_player)
                s_prime = agent.encode_state(new_board)

                # compute target value for s'
                if is_terminal(new_board):
                    DRAW_VALUE = 0.7  # 0.6–0.8 ist typisch, höher => mehr Risiko Richtung Sieg

                    winner = get_winner(new_board)
                    if winner == 'X':
                        target = 1.0
                    elif winner == 'O':
                        target = 0.0
                    else:
                        # Unentschieden: nicht wie Loss!
                        target = DRAW_VALUE

                    V[s_prime] = target
                else:
                    target = V.get(s_prime, 0.5)
                    V.setdefault(s_prime, target)

                # TD(0) update ALWAYS (simpler + works well)
                V[s] = V[s] + step_size * (target - V[s])

                board = new_board

        # save once after training
        with open(model_file_name, "wb") as f:
            pickle.dump(V, f)

        print(f"Training complete. Model saved to {model_file_name}")
            
    #apply a trained RL agent in a game aghainst a human
    else: #training_mode==False
        board = engine.get_initial_board()
        model = agent.load_model(model_file_name) # <- API to fulfill by own agent implementation: load a trained model from a file (the model can have any format, as only your agent is going to use it internally)
        print('You are player O, the computer starts.')

        while True:
            turn = engine.whos_turn(board)
            if turn=='X': #get the agent's input, make the respective move
                field = agent.get_best_action(board, model, turn, epsilon=0.0, use_minimax=True)
                board = engine.make_move(board, field, turn)
                assert(board!='')
            else: #get player's input (until valid) and make the respective move
                while True:
                    field = input("Which field to set? ")
                    board = engine.make_move(board, field, turn)
                    if board!='':
                        break

            #print new state, evaluate game
            print('Game after ' + turn + "'s move: ")
            engine.print_board(board, False)
            game_over, who_won, reward = engine.evaluate(board)

            if game_over:
                print('The game is over. ' + who_won + ' won.')
                break

    return # end of main()


# start the script if executed directly    
if __name__ == '__main__':
    
    main()
