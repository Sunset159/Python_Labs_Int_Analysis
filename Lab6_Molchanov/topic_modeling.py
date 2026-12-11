import argparse
import json
import os
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import math
from wordcloud import WordCloud

# sklearn для nmf
from sklearn.feature_extraction.text import TfidfVectorizer, CountVectorizer
from sklearn.decomposition import NMF

# gensim для lda и coherence
import gensim
from gensim import corpora
from gensim.models import LdaModel, CoherenceModel

import nltk
from nltk.corpus import stopwords
from nltk.tokenize import word_tokenize

# качаем стоп-слова при первом запуске
nltk.download('punkt', quiet=True)
nltk.download('stopwords', quiet=True)

# Подготовка данных

def load_data(dataset_name):
    print(f"Загрузка датасета: {dataset_name}...")

    if dataset_name == 'news':
        texts = [
            "В Москве прошла конференция по искусственному интеллекту. Ученые обсудили новые модели машинного обучения.",
            "Центральный банк повысил ключевую ставку. Экономисты прогнозируют рост инфляции в следующем квартале.",
            "Сборная России по футболу выиграла товарищеский матч. Болельщики празднуют победу.",
            "Новый смартфон поступил в продажу. Обзор характеристик камеры и процессора гаджета."
        ] * 65  # размножаем базовые тексты до ~260 документов
    elif dataset_name == 'products':
        texts = [
            "Отличный смартфон, батарея держит долго, камера супер. Рекомендую к покупке!",
            "Ужасное качество сборки, товар пришел с царапинами. Доставка заняла месяц.",
            "Кроссовки удобные, размер соответствует. Материал дышащий, подходят для бега.",
            "Кофеварка работает отлично, готовит вкусный эспрессо. Но очень шумная при работе."
        ] * 65
    else:
        raise ValueError(
            "Неизвестный датасет. Используйте 'news' или 'products'.")

    return texts

# Предобработка текста

def preprocess_texts(texts):
    stop_words = set(stopwords.words('russian'))
    processed_texts = []

    for text in texts:
        # токенизация, нижний регистр, удаление пунктуации и стоп-слов
        tokens = word_tokenize(text.lower(), language="russian")
        tokens = [word for word in tokens if word.isalpha()
                  and word not in stop_words]
        processed_texts.append(tokens)

    return processed_texts

# Функции визуализации и оценки

def plot_top_words(model_components, feature_names, n_top_words, title, output_prefix):
    # автоматически считаем сетку графиков в зависимости от количества тем
    n_topics = len(model_components)
    n_cols = 5
    n_rows = math.ceil(n_topics / n_cols)

    fig, axes = plt.subplots(
        n_rows, n_cols, figsize=(30, 7.5 * n_rows), sharex=True)
    axes = axes.flatten() if n_topics > 1 else [axes]

    for topic_idx, topic in enumerate(model_components):
        top_features_ind = topic.argsort()[:-n_top_words - 1:-1]
        top_features = [feature_names[i] for i in top_features_ind]
        weights = topic[top_features_ind]

        ax = axes[topic_idx]
        ax.barh(top_features, weights, height=0.7)
        ax.set_title(f'Topic {topic_idx + 1}', fontdict={'fontsize': 20})
        ax.invert_yaxis()

    # скрываем пустые графики если тем меньше чем мест в сетке
    for i in range(n_topics, len(axes)):
        axes[i].axis('off')

    plt.subplots_adjust(top=0.90, bottom=0.05, wspace=0.9, hspace=0.3)
    plt.suptitle(title, fontsize=30)
    plt.savefig(f"{output_prefix}_{title.replace(' ', '_')}.png")
    plt.close()

def plot_coherence(coherence_scores, k_values, method, output_prefix):
    # график зависимости coherence от количества тем
    plt.figure(figsize=(10, 6))
    plt.plot(k_values, coherence_scores, marker='o')
    plt.title(f'Coherence Score vs Number of Topics ({method.upper()})')
    plt.xlabel('Number of Topics (K)')
    plt.ylabel('Coherence Score (c_v)')
    plt.grid(True)
    plt.savefig(f"{output_prefix}_coherence_{method}.png")
    plt.close()

def save_wordclouds(topics_dict, output_prefix):
    # рисуем облака слов для каждой темы
    for topic_id, words in topics_dict.items():
        word_freq = {word: weight for word, weight in words}
        wc = WordCloud(width=800, height=400,
                       background_color='white').generate_from_frequencies(word_freq)
        plt.figure(figsize=(10, 5))
        plt.imshow(wc, interpolation='bilinear')
        plt.axis('off')
        plt.title(f'Topic {topic_id} Word Cloud')
        plt.savefig(f"{output_prefix}_wordcloud_topic_{topic_id}.png")
        plt.close()

# Реализация методов (LDA и NMF)

def run_lda(texts, num_topics, output_prefix, n_top_words=10):
    print(f"Запуск LDA с {num_topics} темами...")
    # для lda лучше countvectorizer это классика
    vectorizer = CountVectorizer(max_features=1000)
    X = vectorizer.fit_transform([" ".join(t) for t in texts])
    feature_names = vectorizer.get_feature_names_out()

    # сам lda берем из gensim
    dictionary = corpora.Dictionary(texts)
    corpus = [dictionary.doc2bow(text) for text in texts]
    lda_model = LdaModel(corpus=corpus, id2word=dictionary,
                         num_topics=num_topics, passes=15, random_state=42)

    # считаем метрику coherence
    coherence_model = CoherenceModel(
        model=lda_model, texts=texts, dictionary=dictionary, coherence='c_v')
    coherence_score = coherence_model.get_coherence()
    print(f"LDA Coherence Score: {coherence_score:.4f}")

    # вытаскиваем топики и мапим обратно в вектора для графиков
    topics_dict = {}
    model_components = []
    for idx in range(num_topics):
        terms = lda_model.get_topic_terms(idx, topn=n_top_words)
        topics_dict[idx] = [(dictionary[word_id], float(weight))
                            for word_id, weight in terms]

        arr = np.zeros(len(feature_names))
        for word_id, weight in terms:
            word = dictionary[word_id]
            if word in vectorizer.vocabulary_:
                arr[vectorizer.vocabulary_[word]] = weight
        model_components.append(arr)

    # визуализация
    plot_top_words(np.array(model_components), feature_names,
                   n_top_words, 'LDA Topics', output_prefix)
    save_wordclouds(topics_dict, output_prefix)

    return topics_dict, coherence_score

def run_nmf(texts, num_topics, output_prefix, n_top_words=10):
    print(f"Запуск NMF с {num_topics} темами...")
    # для nmf используем tf-idf
    tfidf_vectorizer = TfidfVectorizer(max_features=1000)
    tfidf = tfidf_vectorizer.fit_transform([" ".join(t) for t in texts])
    tfidf_feature_names = tfidf_vectorizer.get_feature_names_out()

    nmf_model = NMF(n_components=num_topics, random_state=42, init='nndsvd')
    nmf_model.fit(tfidf)

    # готовим данные для оценки coherence через gensim
    dictionary = corpora.Dictionary(texts)
    topics_words = []
    topics_dict = {}

    for topic_idx, topic in enumerate(nmf_model.components_):
        top_features_ind = topic.argsort()[:-n_top_words - 1:-1]
        top_words = [tfidf_feature_names[i] for i in top_features_ind]
        topics_words.append(top_words)
        topics_dict[topic_idx] = [
            (tfidf_feature_names[i], float(topic[i])) for i in top_features_ind]

    coherence_model = CoherenceModel(
        topics=topics_words, texts=texts, dictionary=dictionary, coherence='c_v')
    coherence_score = coherence_model.get_coherence()
    print(f"NMF Coherence Score: {coherence_score:.4f}")

    # визуализация
    plot_top_words(nmf_model.components_, tfidf_feature_names,
                   n_top_words, 'NMF Topics', output_prefix)
    save_wordclouds(topics_dict, output_prefix)

    return topics_dict, coherence_score

# Автоматический подбор K (CLI требование)

def find_best_k(texts, method, output_prefix):
    # перебираем k от 3 до 20 чтобы найти пик на графике
    k_values = range(3, 21)
    coherence_scores = []

    dictionary = corpora.Dictionary(texts)
    corpus = [dictionary.doc2bow(text) for text in texts]

    for k in k_values:
        if method == 'lda':
            model = LdaModel(corpus=corpus, id2word=dictionary,
                             num_topics=k, passes=5, random_state=42)
            cm = CoherenceModel(model=model, texts=texts,
                                dictionary=dictionary, coherence='c_v')
        elif method == 'nmf':
            vectorizer = TfidfVectorizer(max_features=1000)
            X = vectorizer.fit_transform([" ".join(t) for t in texts])
            model = NMF(n_components=k, random_state=42)
            model.fit(X)
            feature_names = vectorizer.get_feature_names_out()
            topics_words = [[feature_names[i] for i in topic.argsort()[:-11:-1]]
                            for topic in model.components_]
            cm = CoherenceModel(topics=topics_words, texts=texts,
                                dictionary=dictionary, coherence='c_v')

        score = cm.get_coherence()
        coherence_scores.append(score)
        print(f"K={k}, Coherence={score:.4f}")

    plot_coherence(coherence_scores, k_values, method, output_prefix)
    # берем k где метрика максимальная
    best_k = k_values[np.argmax(coherence_scores)]
    print(
        f"Лучшее количество тем для {method.upper()}: {best_k} (Score: {max(coherence_scores):.4f})")
    return best_k

# Сборка CLI

def main():
    parser = argparse.ArgumentParser(
        description="Thematic Modeling CLI (LDA & NMF)")
    parser.add_argument('--dataset', type=str, required=True,
                        choices=['news', 'products'], help='Датасет')
    parser.add_argument('--method', type=str, default='both',
                        choices=['lda', 'nmf', 'both'], help='Метод моделирования')
    parser.add_argument('--topics', type=str, default='10',
                        help='Количество тем или "auto"')
    parser.add_argument('--compare', action='store_true',
                        help='Сравнить LDA и NMF на одном датасете')
    parser.add_argument('--output', type=str, default='output',
                        help='Префикс для файлов результатов')
    args = parser.parse_args()

    # загружаем и чистим тексты
    raw_texts = load_data(args.dataset)
    texts = preprocess_texts(raw_texts)

    results = {}

    # если auto — ищем лучшее k перебором
    if args.topics == 'auto':
        if args.method in ['lda', 'both']:
            print("--- Поиск лучшего K для LDA ---")
            best_k_lda = find_best_k(texts, 'lda', f"{args.output}_auto")
        if args.method in ['nmf', 'both']:
            print("--- Поиск лучшего K для NMF ---")
            best_k_nmf = find_best_k(texts, 'nmf', f"{args.output}_auto")
    else:
        num_topics = int(args.topics)
        best_k_lda = best_k_nmf = num_topics

    # запускаем выбранные методы
    if args.method == 'lda' or args.compare:
        topics, score = run_lda(texts, best_k_lda, args.output)
        results['LDA'] = {'topics': topics, 'coherence': score}

    if args.method == 'nmf' or args.compare:
        topics, score = run_nmf(texts, best_k_nmf, args.output)
        results['NMF'] = {'topics': topics, 'coherence': score}

    # сохраняем все в json для отчета
    json_path = f"{args.output}_results.json"
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=4)
    print(f"Результаты сохранены в {json_path}")

    # выводим сравнение в консоль если просили
    if args.compare:
        print("\n=== Сравнение методов ===")
        for method, data in results.items():
            print(f"{method}: Coherence = {data['coherence']:.4f}")


if __name__ == "__main__":
    main()