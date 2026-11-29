package com.example.fw.query;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

import org.springframework.core.io.Resource;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;

/** Reads the SQL files ({@code *.example_sql}) under {@code classpath*:<rootPath>/} plus the extra files. */
public class ExampleQueryLoader implements FwQueryLoader {

    public static final String EXTENSION = ".example_sql";

    private String rootPath = "query";
    private List<String> extraFiles = new ArrayList<>();

    @Override
    public List<String> load() {
        List<String> names = new ArrayList<>();
        PathMatchingResourcePatternResolver resolver = new PathMatchingResourcePatternResolver();
        try {
            for (Resource r : resolver.getResources("classpath*:" + rootPath + "/**/*" + EXTENSION)) {
                names.add(r.getFilename());
            }
        } catch (IOException e) {
            throw new IllegalStateException("cannot list the query files under " + rootPath, e);
        }
        names.addAll(extraFiles);
        return names;
    }

    public String getRootPath() {
        return rootPath;
    }

    public void setRootPath(String rootPath) {
        this.rootPath = rootPath;
    }

    public List<String> getExtraFiles() {
        return extraFiles;
    }

    public void setExtraFiles(List<String> extraFiles) {
        this.extraFiles = extraFiles == null ? new ArrayList<>() : new ArrayList<>(extraFiles);
    }

    public String getExtraFilesText() {
        return String.join(",", extraFiles);
    }
}
