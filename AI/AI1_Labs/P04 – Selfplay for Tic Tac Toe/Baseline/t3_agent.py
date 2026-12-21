import pickle
import random
import t3_engine as engine


def load_model(file_name):
    """
        Loads the trained value function V(s) from disk.
        The model is expected to be a dictionary:
            { state_string : value }
        """
    with open(file_name, "rb") as f:
        model = pickle.load(f)
    return model

def get_best_action(board, model, turn):
    """
    Greedy TD policy:
    X maximizes V(s'), O minimizes V(s')
    """

    legal_moves = []

    # Use engine if available
    if hasattr(engine, 'get_legal_moves'):
        legal_moves = engine.get_legal_moves(board)
    else:
        legal_moves = [i + 1 for i in range(9) if board[i] == ' ']

    best_value = None
    best_moves = []

    for field in legal_moves:
        i = field - 1  # convert to 0-based index

        next_board = board[:i] + turn + board[i+1:]
        value = model.get(next_board, 0.5)

        if best_value is None:
            best_value = value
            best_moves = [field]
        else:
            better = (value > best_value) if turn == 'X' else (value < best_value)
            if better:
                best_value = value
                best_moves = [field]
            elif value == best_value:
                best_moves.append(field)

    # Safety fallback (should never happen)
    if not best_moves:
        return random.choice(legal_moves)

    return random.choice(best_moves)

def encode_state(board):
    """
    Converts board list to a string key for V(s).
    Example: ['X','O',' ','X',' ',' ','O',' ',' ']
        -> "XO X  O  "
    """
    return "".join(board)

