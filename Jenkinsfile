pipeline {
  agent { label 'docker-linux' }
  options { disableConcurrentBuilds(); skipDefaultCheckout(true); timeout(time: 45, unit: 'MINUTES') }
  parameters { booleanParam(name: 'DEPLOY', defaultValue: false, description: 'Deploy this trusted main build to EC2') }
  stages {
    stage('Checkout') {
      steps {
        deleteDir()
        checkout scm
        script {
          env.RELEASE = sh(script: 'git rev-parse HEAD', returnStdout: true).trim() + '-' + env.BUILD_NUMBER
          env.RUN_ID = 'crop-' + sh(script: 'echo "$BUILD_TAG" | sha256sum | cut -c1-16', returnStdout: true).trim()
        }
      }
    }
    stage('Environment') {
      steps { sh 'docker info >/dev/null && docker compose version && mkdir reports' }
    }
    stage('Test') {
      steps {
        sh '''
          docker build --target test -t "$RUN_ID" .
          docker create --name "$RUN_ID" --network none "$RUN_ID"
          docker start -a "$RUN_ID" || true
          docker cp "$RUN_ID:/tmp/tests.xml" reports/
          docker cp "$RUN_ID:/tmp/coverage.xml" reports/
          test "$(docker inspect -f '{{.State.ExitCode}}' "$RUN_ID")" = 0
        '''
      }
      post { always { junit 'reports/tests.xml'; archiveArtifacts artifacts: 'reports/*.xml', allowEmptyArchive: true } }
    }
    stage('Build') {
      steps { sh 'docker build -t "croppulse:$RELEASE" .' }
    }
    stage('Smoke test') {
      steps { sh 'bash scripts/smoke.sh' }
    }
    stage('Release') {
      when { expression { params.DEPLOY && (env.BRANCH_NAME == 'main' || env.GIT_BRANCH == 'origin/main') } }
      steps {
        input message: "Deploy ${env.RELEASE} to the configured EC2 demo?"
        sshagent(credentials: ['crop-ec2']) { sh 'bash scripts/publish.sh' }
      }
    }
  }
  post {
    always {
      sh '''
        if [ -n "$RUN_ID" ]; then
          docker rm -f "$RUN_ID" "$RUN_ID-web" || true
          docker volume rm "$RUN_ID-data" || true
          docker image rm "$RUN_ID" || true
        fi
      '''
    }
  }
}
