import argparse
import json
import os
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import scipy.sparse as sp

# отключаем предупреждение openblas для implicit
# без этого библиотека иногда падает или спамит в консоль при старте
os.environ['OPENBLAS_NUM_THREADS'] = '1'

# класс для исправления ошибки сохранения numpy типов в json
# стандартный json не умеет в np.int64 или np.float32
class NumpyEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        return super(NumpyEncoder, self).default(obj)

# ==========================================
# 1. Загрузка и генерация данных (eda)
# ==========================================
def generate_mock_data():
    """генерирует данные, структурно похожие на movielens, для быстрого теста"""
    np.random.seed(42)
    n_users, n_items = 200, 100
    ratings = []
    
    genres = ['action', 'comedy', 'drama', 'horror', 'sci-fi']
    item_features = []
    for i in range(n_items):
        item_genres = np.random.choice(genres, size=2, replace=False)
        item_features.append({
            'item_id': i, 
            'title': f'Movie {i}', 
            'description': f"A great {' and '.join(item_genres)} movie about life."
        })
        for u in range(n_users):
            # заполняем матрицу не полностью, а рандомно
            if np.random.rand() > 0.8:
                if np.any([g in u_prefs(u) for g in item_genres]):
                    ratings.append({'user_id': u, 'item_id': i, 'rating': np.random.choice([4.0, 5.0])})
                else:
                    ratings.append({'user_id': u, 'item_id': i, 'rating': np.random.choice([1.0, 2.0])})
                    
    df_ratings = pd.DataFrame(ratings)
    df_items = pd.DataFrame(item_features)
    return df_ratings, df_items

def u_prefs(u):
    genres = ['action', 'comedy', 'drama', 'horror', 'sci-fi']
    return [genres[u % len(genres)]]

def perform_eda(ratings, items):
    print("\n=== EDA ===")
    n_users = ratings['user_id'].nunique()
    n_items = ratings['item_id'].nunique()
    n_ratings = len(ratings)
    # считаем разреженность матрицы (сколько пустых ячеек)
    sparsity = 1.0 - (n_ratings / (n_users * n_items))
    
    print(f"Размер: {n_ratings} оценок, {n_users} пользователей, {n_items} объектов")
    print(f"Разреженность (Sparsity): {sparsity:.4%}")
    print(f"Средняя активность пользователя: {n_ratings / n_users:.1f} оценок")
    
    # строим график распределения оценок
    plt.figure(figsize=(8, 4))
    plt.hist(ratings['rating'], bins=10, edgecolor='black')
    plt.title('Распределение оценок')
    plt.xlabel('Оценка')
    plt.ylabel('Частота')
    plt.savefig('rating_distribution.png')
    plt.close()

# ==========================================
# 2. Честный сплит (Train/Test)
# ==========================================
def train_test_split_loo(ratings, test_size=0.2):
    """leave-one-out / random split с гарантией, что у юзера останется история"""
    train_list, test_list = [], []
    for user_id, group in ratings.groupby('user_id'):
        # если у юзера мало оценок, кидаем всё в трейн
        # иначе не сможем построить профиль
        if len(group) < 5: 
            train_list.append(group)
            continue
        test = group.sample(frac=test_size, random_state=42)
        train = group.drop(test.index)
        train_list.append(train)
        test_list.append(test)
    
    return pd.concat(train_list), pd.concat(test_list)

# ==========================================
# 3. Модели (Бейзлайн, Контентная, SVD, ALS)
# ==========================================
class PopularityRecommender:
    # самый простой бейзлайн: рекомендует то, что в целом популярно
    def fit(self, train_ratings):
        item_stats = train_ratings.groupby('item_id')['rating'].agg(['mean', 'count'])
        # берем только фильмы с достаточным числом оценок
        item_stats = item_stats[item_stats['count'] >= 5]
        # считаем скор как среднее * логарифм от количества
        item_stats['score'] = item_stats['mean'] * np.log1p(item_stats['count'])
        self.popular_items = item_stats.sort_values('score', ascending=False).index.tolist()
        
    def recommend(self, user_id, train_user_items, k=10):
        recs = [i for i in self.popular_items if i not in train_user_items][:k]
        return recs

class ContentBasedRecommender:
    # контентная модель на основе tf-idf по описанию
    def fit(self, items):
        self.items = items.set_index('item_id')
        # создаем словарь для перевода реального movieid в индекс строки (0, 1, 2...)
        # потому что матрица tf-idf индексируется с нуля
        self.item_id_to_idx = {item_id: idx for idx, item_id in enumerate(self.items.index)}
        
        tfidf = TfidfVectorizer(max_features=5000, stop_words='english')
        self.tfidf_matrix = tfidf.fit_transform(self.items['description'])
        
    def recommend(self, user_id, train_user_items, k=10):
        # переводим id фильмов в индексы строк матрицы
        user_item_indices = [self.item_id_to_idx[i] for i in train_user_items if i in self.item_id_to_idx]
        if not user_item_indices: return []
        
        # строим профиль юзера как среднее векторов просмотренных фильмов
        user_profile = np.asarray(self.tfidf_matrix[user_item_indices].mean(axis=0)).reshape(1, -1)
        # считаем косинусное сходство с остальными
        sims = cosine_similarity(user_profile, self.tfidf_matrix).ravel()
        
        order = sims.argsort()[::-1]
        
        recs = []
        for idx in order:
            item_id = self.items.index[idx]
            if item_id not in train_user_items:
                recs.append(item_id)
            if len(recs) == k:
                break
        return recs

class SVDRecommender:
    # матричная факторизация через библиотеку surprise
    def fit(self, train_ratings):
        from surprise import SVD, Dataset, Reader
        reader = Reader(rating_scale=(1, 5))
        data = Dataset.load_from_df(train_ratings[['user_id', 'item_id', 'rating']], reader)
        trainset = data.build_full_trainset()
        self.model = SVD(n_factors=50, random_state=42)
        self.model.fit(trainset)
        self.all_items = train_ratings['item_id'].unique()

    def recommend(self, user_id, train_user_items, k=10):
        predictions = []
        for item_id in self.all_items:
            if item_id not in train_user_items:
                # предсказываем оценку и сохраняем
                pred = self.model.predict(user_id, item_id).est
                predictions.append((item_id, pred))
        
        predictions.sort(key=lambda x: x[1], reverse=True)
        return [item for item, score in predictions[:k]]

class ALSRecommender:
    # alternating least squares из библиотеки implicit
    def fit(self, train_ratings):
        import implicit
        # неявный фидбек: считаем лайком только оценки >= 4
        train_implicit = train_ratings[train_ratings['rating'] >= 4.0].copy()
        
        # implicit требует плотные индексы от 0 до n-1
        users = train_implicit['user_id'].unique()
        items = train_implicit['item_id'].unique()
        self.user_map = {u: i for i, u in enumerate(users)}
        self.item_map = {i: j for j, i in enumerate(items)}
        self.item_map_inv = {j: i for j, i in enumerate(items)}
        
        rows = train_implicit['user_id'].map(self.user_map)
        cols = train_implicit['item_id'].map(self.item_map)
        data = np.ones(len(train_implicit))
        
        # создаем разреженную матрицу
        self.sparse_matrix = sp.csr_matrix((data, (rows, cols)), shape=(len(users), len(items)))
        
        self.model = implicit.als.AlternatingLeastSquares(factors=64, iterations=15, random_state=42)
        self.model.fit(self.sparse_matrix)

    def recommend(self, user_id, train_user_items, k=10):
        if user_id not in self.user_map: return []
        
        user_idx = self.user_map[user_id]
        # просим чуть больше рекомендаций на случай если попадется уже виденное
        item_indices, scores = self.model.recommend(user_idx, self.sparse_matrix[user_idx], N=k+len(train_user_items))
        
        recs = []
        for idx in item_indices:
            item_id = self.item_map_inv[idx]
            if item_id not in train_user_items:
                recs.append(item_id)
            if len(recs) == k: break
        return recs

# ==========================================
# 4. Метрики
# ==========================================
def precision_at_k(recs, relevant, k):
    return len(set(recs[:k]) & set(relevant)) / k

def recall_at_k(recs, relevant, k):
    if len(relevant) == 0: return 0
    return len(set(recs[:k]) & set(relevant)) / len(relevant)

def ndcg_at_k(recs, relevant, k):
    dcg = 0.0
    for i, item in enumerate(recs[:k]):
        if item in relevant:
            # позиция в логарифме для штрафа за то что фильм ниже в списке
            dcg += 1.0 / np.log2(i + 2)
    # идеальный dcg если бы все релевантные стояли в начале
    idcg = sum(1.0 / np.log2(i + 2) for i in range(min(len(relevant), k)))
    return dcg / idcg if idcg > 0 else 0.0

def evaluate_model(model, name, test_ratings, train_ratings, k=10):
    print(f"Оценка модели: {name}...")
    metrics = {'P@K': [], 'R@K': [], 'NDCG@K': []}
    
    # считаем релевантным только то что юзеру понравилось (4 и 5)
    test_relevant = test_ratings[test_ratings['rating'] >= 4.0]
    
    for user_id, group in test_relevant.groupby('user_id'):
        relevant_items = group['item_id'].tolist()
        # получаем список уже просмотренных юзером фильмов из трейна
        seen_items = train_ratings[train_ratings['user_id'] == user_id]['item_id'].tolist()
        
        recs = model.recommend(user_id, seen_items, k=k)
        
        metrics['P@K'].append(precision_at_k(recs, relevant_items, k))
        metrics['R@K'].append(recall_at_k(recs, relevant_items, k))
        metrics['NDCG@K'].append(ndcg_at_k(recs, relevant_items, k))
        
    return {
        'Model': name,
        'Precision@K': np.mean(metrics['P@K']),
        'Recall@K': np.mean(metrics['R@K']),
        'NDCG@K': np.mean(metrics['NDCG@K'])
    }

# ==========================================
# 5. CLI
# ==========================================
def main():
    parser = argparse.ArgumentParser(description="RecSys Experiment Pipeline")
    parser.add_argument("--dataset", type=str, default="mock", help="Название датасета")
    parser.add_argument("--model", type=str, default="all", choices=["popular", "content", "svd", "als", "all"], help="Модель для запуска")
    parser.add_argument("--k", type=int, default=10, help="K для метрик")
    parser.add_argument("--output", type=str, default="results", help="Директория для сохранения")
    parser.add_argument("--evaluate", action="store_true", help="Запустить оценку моделей")
    args = parser.parse_args()
    
    os.makedirs(args.output, exist_ok=True)
    
    # 1. данные
    print(f"Загрузка датасета: {args.dataset}...")
    if args.dataset == "mock":
        ratings, items = generate_mock_data()
    else:
        print("Загрузка файлов ratings.csv и movies.csv...")
        ratings = pd.read_csv('ratings.csv')
        ratings = ratings.rename(columns={'userId': 'user_id', 'movieId': 'item_id'})
        
        items = pd.read_csv('movies.csv')
        items = items.rename(columns={'movieId': 'item_id'})
        # используем жанры как описание для tf-idf
        items['description'] = items['genres'].str.replace('|', ' ', regex=False)
    
    # 2. eda
    perform_eda(ratings, items)
    
    # 3. сплит
    train, test = train_test_split_loo(ratings)
    print(f"Train размер: {len(train)}, Test размер: {len(test)}")
    
    # 4. выбор моделей
    models_to_run = []
    if args.model in ['all', 'popular']: models_to_run.append(('Popularity', PopularityRecommender()))
    if args.model in ['all', 'content']: models_to_run.append(('Content (TF-IDF)', ContentBasedRecommender()))
    if args.model in ['all', 'svd']: models_to_run.append(('SVD (Surprise)', SVDRecommender()))
    if args.model in ['all', 'als']: models_to_run.append(('ALS (Implicit)', ALSRecommender()))
    
    results = []
    recs_json = {}
    
    for name, model in models_to_run:
        print(f"\nОбучение: {name}")
        if name == 'Content (TF-IDF)':
            model.fit(items)
        else:
            model.fit(train)
        
        # собираем рекомендации для первых 5 юзеров для отчета
        sample_users = test['user_id'].unique()[:5]
        recs_json[name] = {}
        for u in sample_users:
            seen = train[train['user_id'] == u]['item_id'].tolist()
            recs_json[name][str(u)] = model.recommend(u, seen, k=args.k)
            
        # оценка
        if args.evaluate:
            res = evaluate_model(model, name, test, train, k=args.k)
            results.append(res)
            print(f"  {res}")

    # 5. сохранение артефактов
    if args.evaluate and results:
        df_metrics = pd.DataFrame(results)
        df_metrics.to_csv(f"{args.output}/metrics.csv", index=False)
        print(f"\nМетрики сохранены в {args.output}/metrics.csv")
        
    with open(f"{args.output}/recs.json", "w", encoding="utf-8") as f:
        # используем numpyencoder чтобы не было ошибки при сохранении int64
        json.dump(recs_json, f, indent=4, cls=NumpyEncoder) 
        print(f"Примеры рекомендаций сохранены в {args.output}/recs.json")

if __name__ == "__main__":
    main()