import pickle
import random
import t3_engine as engine

def _board_to_str(board):
    # akzeptiert board als string oder list/tuple
    if isinstance(board, str):
        return board
    return "".join(board)

# 8 Symmetrien für 3x3 (Index 0..8)
_SYM_MAPS = [
    [0,1,2,3,4,5,6,7,8],  # identity
    [6,3,0,7,4,1,8,5,2],  # rot 90
    [8,7,6,5,4,3,2,1,0],  # rot 180
    [2,5,8,1,4,7,0,3,6],  # rot 270
    [2,1,0,5,4,3,8,7,6],  # mirror vertical
    [6,7,8,3,4,5,0,1,2],  # mirror horizontal
    [0,3,6,1,4,7,2,5,8],  # mirror main diagonal
    [8,5,2,7,4,1,6,3,0],  # mirror anti diagonal
]

def canonical_state(board):
    s = _board_to_str(board)
    # nimm die lexikographisch kleinste Darstellung unter Symmetrien
    reps = []
    for m in _SYM_MAPS:
        reps.append("".join(s[i] for i in m))
    return min(reps)

def load_model(file_name):
    """
        Lädt die trainierte Wertfunktion V(s) von der Festplatte.
        Erwartet ein Dictionary: { state_string : value }.
        Bei leerer / unvollständiger Datei wird ein leeres Dict zurückgegeben.
    """
    import os
    if os.path.getsize(file_name) == 0:
        return {}
    with open(file_name, "rb") as f:
        try:
            model = pickle.load(f)
        except EOFError:
            # Datei leer oder abgeschnitten
            return {}
    if not isinstance(model, dict):
        raise ValueError("Geladenes Model ist kein Dict")
    return model

def get_best_action(board, model, turn, epsilon=0.0, use_minimax=False):
    board_str = _board_to_str(board)
    moves = _legal_moves(board_str)
    if not moves:
        return None

    # Exploration (nur Training)
    if epsilon > 0.0 and random.random() < epsilon:
        return random.choice(moves)

    # --- Minimax safety layer (Punkt 6) ---
    safe_moves = moves
    if use_minimax:
        scored = []
        for mv in moves:
            nb = _apply_move(board_str, mv, turn)
            score_x_perspective = _minimax(nb, 'O' if turn == 'X' else 'X')
            # score_x_perspective: +1 gut für X, -1 gut für O
            # Aus Sicht des Spielers am Zug:
            score_for_current = score_x_perspective if turn == 'X' else -score_x_perspective
            scored.append((mv, score_for_current))

        # “nicht verlieren” heißt score_for_current >= 0 (draw oder win)
        safe_moves = [mv for mv, sc in scored if sc >= 0]
        if not safe_moves:
            # falls unvermeidbar: nimm den besten (max sc) trotzdem
            best_sc = max(sc for _, sc in scored)
            safe_moves = [mv for mv, sc in scored if sc == best_sc]

    # --- RL tie-break: wähle unter safe_moves den besten Value ---
    best_moves = []
    best_value = None

    for mv in safe_moves:
        nb = _apply_move(board_str, mv, turn)
        sp = encode_state(nb)  # canonical
        v = model.get(sp, 0.5)

        # model ist “aus X-Sicht”: X maximiert, O minimiert
        if best_value is None:
            best_value = v
            best_moves = [mv]
        else:
            better = (v > best_value) if turn == 'X' else (v < best_value)
            if better:
                best_value = v
                best_moves = [mv]
            elif abs(v - best_value) < 1e-12:
                best_moves.append(mv)

    return random.choice(best_moves)


def encode_state(board):
    return canonical_state(board)


def _legal_moves(board_str):
    # freie Felder sind ' ' (space)
    return [i+1 for i, c in enumerate(board_str) if c == ' ']

def _apply_move(board_str, field, symbol):
    idx = int(field) - 1
    return board_str[:idx] + symbol + board_str[idx+1:]

def _terminal_value(board_str):
    # nutze engine.evaluate wenn vorhanden
    game_over, who_won, reward = engine.evaluate(board_str)
    if not game_over:
        return None
    # reward ist aus X-Sicht: +1 X win, -1 O win, 0 draw
    return int(reward)

def _minimax(board_str, turn, alpha=-2, beta=2):
    tv = _terminal_value(board_str)
    if tv is not None:
        return tv  # +1 / 0 / -1 aus X-Sicht

    moves = _legal_moves(board_str)
    if turn == 'X':
        best = -2
        for mv in moves:
            nb = _apply_move(board_str, mv, 'X')
            val = _minimax(nb, 'O', alpha, beta)
            best = max(best, val)
            alpha = max(alpha, best)
            if beta <= alpha:
                break
        return best
    else:  # turn == 'O'
        best = 2
        for mv in moves:
            nb = _apply_move(board_str, mv, 'O')
            val = _minimax(nb, 'X', alpha, beta)
            best = min(best, val)
            beta = min(beta, best)
            if beta <= alpha:
                break
        return best


