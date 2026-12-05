import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.anserini.search.SimpleSearcher;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Map;

class HotpotLucene {
    public static void main(String[] args) throws Exception {
        var json = new ObjectMapper();
        try (var search = new SimpleSearcher(args[0]);
             var input = new BufferedReader(
                     new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            search.set_bm25(0.9f, 0.4f);
            System.out.println(json.writeValueAsString(Map.of("documents", search.get_total_num_docs())));
            for (String row; (row = input.readLine()) != null; ) {
                JsonNode request = json.readTree(row);
                var hits = json.createArrayNode();
                for (var result : search.search(request.get("query").asText(),
                                                request.get("top_k").asInt())) {
                    String raw = search.doc_raw(result.lucene_docid);
                    if (raw == null) {
                        throw new IllegalStateException("The index must store raw BEIR passages");
                    }
                    ObjectNode document = (ObjectNode) json.readTree(raw);
                    document.put("score", result.score);
                    hits.add(document);
                }
                System.out.println(json.writeValueAsString(hits));
            }
        }
    }
}
