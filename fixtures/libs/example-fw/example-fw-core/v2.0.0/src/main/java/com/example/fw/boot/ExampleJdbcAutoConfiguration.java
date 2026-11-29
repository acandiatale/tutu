package com.example.fw.boot;

import javax.sql.DataSource;

import com.example.fw.cache.FwCacheManager;
import com.example.fw.query.ExampleColumnManager;
import com.example.fw.query.ExampleQueryLoader;
import com.example.fw.query.ExampleQueryManagerImpl;
import com.example.fw.query.FwQueryLoader;

import org.springframework.beans.factory.BeanFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.context.annotation.Bean;
import org.springframework.core.env.Environment;

/**
 * The query beans: {@code queryLoader}, {@code queryManager}, {@code columnManager}, only when a {@link DataSource}
 * bean exists (one the project declares, or Spring Boot's from {@code spring.datasource.*}). Each is registered only
 * when no bean of that name exists. DAO and transaction manager beans are never registered here.
 */
@AutoConfiguration(after = ExampleCoreAutoConfiguration.class,
        afterName = "org.springframework.boot.jdbc.autoconfigure.DataSourceAutoConfiguration")
@ConditionalOnBean(DataSource.class)
public class ExampleJdbcAutoConfiguration {

    public static final String QUERY_LOADER = "queryLoader";
    public static final String QUERY_MANAGER = "queryManager";
    public static final String COLUMN_MANAGER = "columnManager";

    @Bean(name = QUERY_LOADER)
    @ConditionalOnMissingBean(name = QUERY_LOADER)
    ExampleQueryLoader queryLoader(Environment env) {
        ExampleQueryLoader loader = new ExampleQueryLoader();
        loader.setRootPath(ExampleSettings.text(env, "query.root-path", "query"));
        loader.setExtraFiles(ExampleSettings.list(env, "query.extra-files"));
        return loader;
    }

    @Bean(name = QUERY_MANAGER)
    @ConditionalOnMissingBean(name = QUERY_MANAGER)
    ExampleQueryManagerImpl queryManager(BeanFactory beans, ObjectProvider<DataSource> dataSources) {
        ExampleQueryManagerImpl manager = new ExampleQueryManagerImpl();
        manager.setCacheManager(beans.getBean(ExampleCoreAutoConfiguration.CACHE_MANAGER, FwCacheManager.class));
        manager.setQueryLoader(beans.getBean(QUERY_LOADER, FwQueryLoader.class));
        manager.setDataSource(dataSource(beans, dataSources));
        return manager;
    }

    @Bean(name = COLUMN_MANAGER)
    @ConditionalOnMissingBean(name = COLUMN_MANAGER)
    ExampleColumnManager columnManager(BeanFactory beans, ObjectProvider<DataSource> dataSources) {
        ExampleColumnManager manager = new ExampleColumnManager();
        manager.setDataSource(dataSource(beans, dataSources));
        return manager;
    }

    /** The bean named {@code dataSource}, else the only DataSource bean, else none. */
    private static DataSource dataSource(BeanFactory beans, ObjectProvider<DataSource> dataSources) {
        if (beans.containsBean("dataSource")) {
            return beans.getBean("dataSource", DataSource.class);
        }
        return dataSources.getIfUnique();
    }
}
